"""Session directory for the web UI's session switcher — lets a user list
and switch between their own past conversation threads.

Where the rows live is the `SessionStore` port (`app/ports/outbound/sessions.py`; the Postgres adapter explains why it is its own table).

Every row is tenant+principal scoped (SecurityCtx) and, since pattern 49,
domain-scoped too: a session belongs to whichever domain actually ran on
it, since resuming under a DIFFERENT domain would run that domain's
tools/prompt against history never built around them (see
`adapters/outbound/redis/queue.py::publish_request` for the same hazard). `domain`
defaults to `"ecorp"` and is set ONLY on first insert — immutable after,
like `title`.
"""
import asyncio
import logging
from collections.abc import Coroutine, Sequence
from typing import Any

from app.core import metrics
from app.core.config import settings
from app.core.security import SecurityCtx, roles_of, valid_ctx
from app.core.session_access import AccessRules, Action, Decision, allow, decide, deny
from app.core.system_runs import THREAD_PREFIX, StartRules
from app.ports.outbound.checkpointing import checkpointing
from app.ports.outbound.feedback import feedback_store
from app.ports.outbound.jobs import turn_queue
from app.ports.outbound.memory_suggestions import memory_suggestion_store
from app.ports.outbound.sessions import session_store
from app.ports.outbound.trails import answer_trails

logger = logging.getLogger(__name__)

TITLE_MAX_CHARS = 60
SHARED_LIST_LIMIT = 100  # a team's list is bounded like a person's approvals scan (CHAT_APPROVALS_SCAN_LIMIT): the newest are the ones anybody opens
_MARK_TIMEOUT_SECONDS = 2.0

# Thread ids the Telegram channel derives itself (`app/adapters/inbound/channels/telegram/bot.py::
# _thread_id` — `telegram:<person>:<chat id>`, the person being the caller's own id).
# Reserved: a caller may claim one only if it names THEM (app/adapters/inbound/api/routers/chat.py::
# _require_access), or they could squat a real chat user's conversation
# before that user's first message.
TELEGRAM_THREAD_PREFIX = "telegram:"


def _display_title(title: str | None) -> str:
    """The stored title: stripped, defaulted, and cut to `TITLE_MAX_CHARS`.
    One implementation for the two writers (`upsert_session`, `claim_session`)
    so a session's title doesn't depend on which of them created the row."""
    display_title = (title or "New conversation").strip() or "New conversation"
    if len(display_title) > TITLE_MAX_CHARS:
        display_title = display_title[:TITLE_MAX_CHARS].rstrip() + "…"
    return display_title


async def upsert_session(
    ctx: SecurityCtx | None, thread_id: str, title: str | None = None, domain: str = "ecorp"
) -> None:
    """Best-effort write-through at the start of every turn
    (`app/agent/runtime/stream.py::astream_events_turn`, right after seeding) — NOT gated
    on the turn completing, unlike the turn metrics, so a
    rejected/moderated/short-circuited turn still shows up in the session
    list.

    `title`/`domain` are set ONLY on first insert; later turns only
    refresh `last_active_at`, so both stay fixed at the opening turn's
    values. A failing write must not fail the turn — same
    degrade-don't-crash posture as the usage events' write.
    """
    if not valid_ctx(ctx) or not thread_id:
        return
    try:
        await session_store.get().touch(ctx["tenant"], ctx["principal"], thread_id, _display_title(title), domain)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "chat session upsert failed; continuing without recording",
            extra={"error_class": type(exc).__name__},
        )


async def claim_session(
    ctx: SecurityCtx | None, thread_id: str, title: str | None = None, domain: str = "ecorp", *, shared: bool = False, labels: Sequence[str] = ()
) -> bool:
    """The ownership gate for sending a message: claim `thread_id` for `ctx` if nobody has it, then report
    whether `ctx` owns it: `True` for the first claimant and the owner on every later call, `False` for anyone
    else (another tenant, principal or domain) and for an invalid ctx.

    Conversation state (checkpoint, cancel flag, thread lock, submission-dedup key) is keyed by `thread_id`
    alone and the id is client-supplied, so without a gate whoever names an id continues that conversation.
    `upsert_session`, the per-turn bookkeeping, is `ON CONFLICT DO UPDATE` and never asked who owned the row.
    The store makes the claim atomic: of two racers for a new id the loser waits for the winner, then sees its row.

    Unlike `upsert_session` this does NOT swallow a store failure: that one is best-effort and must never fail
    a turn, but this is an authorization decision, and when it can't be made the answer is "no" (the caller
    sees the exception, a 500, not a default-allow).

    `shared` marks a conversation the team may open by role, and `labels` are what the web client tags it with; only a system run's start passes them
    (`system_runs.start`), and the store writes them on the creating insert only.
    """
    if not valid_ctx(ctx) or not thread_id:
        return False
    title_text = _display_title(title)
    if shared:  # named only for a system run's start: every other claim is the call it always was
        return await session_store.get().claim(ctx["tenant"], ctx["principal"], thread_id, title_text, domain, shared=True, labels=labels)
    return await session_store.get().claim(ctx["tenant"], ctx["principal"], thread_id, title_text, domain)


async def list_sessions(ctx: SecurityCtx | None, domain: str | None = "ecorp") -> list[dict[str, Any]]:
    """Every session for ctx's tenant+principal AND `domain` (None: every domain, each row then saying which), most
    recently active first. Owner-level isolation (like `Policy.lower` for
    memories, not tenant-shared documents), with domain as a third
    scoping axis: the same principal's "support" and "sales" conversations
    never appear in each other's switcher."""
    if not valid_ctx(ctx):
        return []
    return [_summary(row) for row in await session_store.get().list(ctx["tenant"], ctx["principal"], domain)]


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    """What the list says about a row beyond the store's columns: whether a pipeline started it (its id is one only the system-run route derives, specs/032)."""
    return {
        **row,
        "system_run": str(row["thread_id"]).startswith(THREAD_PREFIX),
        "labels": list(row.get("labels") or ()),
        "waiting": bool(row.get("waiting")),
        "stopped": row.get("stopped") or None,
    }


async def mark_approval_waiting(ctx: SecurityCtx | None, thread_id: str, *, waiting: bool, domain: str = "ecorp", only_unchecked: bool = False) -> None:
    """Records whether the conversation may be paused for a person, so `GET /chat/approvals` reads only those (RUNTIME_PATTERNS.md 123).

    Best-effort and bounded: it runs beside a turn and must neither fail nor hold one. A pause is marked twice (when its run starts and when it pauses),
    and a row never marked is looked at anyway, so hiding one takes both writes failing."""
    if not valid_ctx(ctx) or not thread_id:
        return
    # In a domain the team may open (shared as a whole, or one system runs start in) the turn may be a teammate's on the owner's thread, so the mark goes to whoever owns
    # the row (the caller was let in before the turn ran); elsewhere only the caller's own row is touched.
    principal = None if access_rules().may_share(domain) else ctx["principal"]
    await _bounded_mark(session_store.get().set_approval_waiting(ctx["tenant"], principal, thread_id, domain, waiting=waiting, only_unchecked=only_unchecked))


async def mark_turn_end(ctx: SecurityCtx | None, thread_id: str, *, waiting: bool, stopped: str | None, domain: str = "ecorp") -> None:
    """How a turn ended, in the one write that settles the waiting mark: also why it stopped before it finished (`timeout`, `cancelled`, `error`), or None. A
    system run has nobody watching its stream, so this is how the team learns it stopped (RUNTIME_PATTERNS.md 163). Best-effort and bounded, as above."""
    if not valid_ctx(ctx) or not thread_id:
        return
    principal = None if access_rules().may_share(domain) else ctx["principal"]
    await _bounded_mark(session_store.get().set_turn_end(ctx["tenant"], principal, thread_id, domain, waiting=waiting, stopped=stopped))


async def _bounded_mark(write: Coroutine[Any, Any, None]) -> None:
    try:
        await asyncio.wait_for(write, timeout=_MARK_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - bookkeeping beside a turn: counted and alerted (ApprovalMarkFailing)
        metrics.agent_approval_mark_failed_total.inc()
        logger.warning("approval_mark_failed", extra={"error_class": type(exc).__name__})


async def waiting_sessions(ctx: SecurityCtx | None, domain: str | None, limit: int) -> list[dict[str, Any]]:
    """The caller's own conversations that may be paused (`SessionStore.list_waiting`); `domain` None is every domain."""
    if not valid_ctx(ctx):
        return []
    return await session_store.get().list_waiting(ctx["tenant"], ctx["principal"], domain, limit)


async def session_belongs_to(ctx: SecurityCtx | None, thread_id: str, domain: str = "ecorp") -> bool:
    """Ownership check, without claiming: GET /chat/sessions/{thread_id}/
    messages and `.../pending_approval`, and `POST /chat/resume` and
    `/chat/cancel` — all of which only ever act on a conversation that
    already exists. (Sending a message uses `claim_session`, which creates
    the row for a new id.) `runtime/stream.py::get_session_messages` reads
    the shared Postgres checkpointer directly, which has no tenant/
    principal/domain to check, so the CALLER must verify ownership here
    first. A targeted row lookup, not a full `list_sessions` scan. Requiring `domain` to match
    too means a thread opened under a different domain reads as "not
    found," same as a different tenant's or principal's thread."""
    if not valid_ctx(ctx) or not thread_id:
        return False
    return await session_store.get().owns(ctx["tenant"], ctx["principal"], thread_id, domain)


def access_rules() -> AccessRules:
    """What the operator declared about shared conversations, read from the settings on each call (a test changes the settings, nothing else caches them)."""
    return AccessRules.from_settings(settings)


async def authorize(ctx: SecurityCtx | None, thread_id: str, domain: str, action: Action) -> Decision:
    """May `ctx` do `action` to this conversation? The owner always may (one lookup, as `session_belongs_to`, so a deployment that shares nothing pays nothing more).
    Anyone else may only in a domain the operator declared shared (or one system runs start in, and then only a conversation created as the team's) and only as
    `app/core/session_access.py` decides from their verified roles. The answer for a conversation that does not exist is the same refusal as for one that is not
    theirs: the API turns both into one 404.

    Every request by a non-owner in a shared domain is counted (`agent_session_access_total`) and logged with the action, what let them in or why they were refused,
    and the thread; the person and tenant are on every log line already (`log_context`). Never raises for a missing role, a missing row or a bad ctx: those are refusals."""
    if not valid_ctx(ctx) or not thread_id:
        return deny("malformed")
    if action is Action.RESUME and StartRules.from_settings(settings).is_runner(roles_of(ctx)):
        # Before the owner's right: a service account that starts runs owns them all, and must never be the one who answers their pauses (specs/032, Principle II).
        logger.warning("session_access", extra={"thread_id": thread_id, "action": action.value, "basis": "denied", "outcome": "denied", "reason": "runner_cannot_answer"})
        return deny("runner_cannot_answer")
    if await session_belongs_to(ctx, thread_id, domain):
        return allow("owner", "owner")
    rules = access_rules()
    if not rules.may_share(domain):
        return deny("not_shared")
    ref = await session_store.get().find(ctx["tenant"], thread_id, domain)
    if ref is None:
        decision = deny("not_found")
    else:
        decision = decide(
            action,
            caller_tenant=ctx["tenant"],
            caller_principal=ctx["principal"],
            caller_roles=roles_of(ctx),
            owner_tenant=ctx["tenant"],  # `find` is scoped to the caller's tenant, so another tenant's thread is "not found" before it gets here
            owner_principal=ref.principal,
            domain=domain,
            rules=rules,
            conversation_shared=ref.shared,
        )
    outcome = "allowed" if decision.allowed else "denied"
    metrics.agent_session_access_total.labels(action=action.value, basis=decision.basis, outcome=outcome).inc()
    logger.info("session_access", extra={"thread_id": thread_id, "action": action.value, "basis": decision.basis, "outcome": outcome, "reason": decision.reason})
    return decision


async def shared_sessions(ctx: SecurityCtx | None, domain: str | None) -> list[dict[str, Any]]:
    """The conversations in the shared domains (`domain` None: all of them) that other people of the caller's tenant own and the caller may at least read, each with what
    the caller may do to it (`can_send`, `can_approve`). Empty unless the operator declared a domain shared AND the caller holds a role. The owner's own are not here:
    they are in `list_sessions`."""
    if not valid_ctx(ctx):
        return []
    rules, roles = access_rules(), roles_of(ctx)
    out: list[dict[str, Any]] = []
    for shared_domain in sorted(rules.domains | rules.flagged_domains):
        if not rules.may_share(shared_domain) or domain not in (None, shared_domain):
            continue
        standing = rules.standing(shared_domain, roles)  # a role of one team opens nothing in another team's domain
        if standing == "none":
            continue
        is_approver = standing == "approver"
        flagged_only = not rules.shares(shared_domain)  # a domain shared only for system runs lists only the conversations they created
        for row in await session_store.get().list_shared(ctx["tenant"], shared_domain, SHARED_LIST_LIMIT, flagged_only=flagged_only):
            if row["principal"] == ctx["principal"]:
                continue
            out.append(_summary({
                "thread_id": row["thread_id"], "title": row["title"], "created_at": row["created_at"], "last_active_at": row["last_active_at"],
                "domain": shared_domain, "shared": True, "can_send": is_approver or rules.readers_can_continue, "can_approve": is_approver,
                "labels": row.get("labels"), "waiting": row.get("waiting"), "stopped": row.get("stopped"),
            }))
    out.sort(key=lambda row: row["last_active_at"], reverse=True)
    return out[:SHARED_LIST_LIMIT]


async def waiting_shared_sessions(ctx: SecurityCtx | None, domain: str | None, limit: int) -> list[dict[str, Any]]:
    """The shared conversations of other people that may be paused and that the caller may ANSWER (an approver only; a reader may look at one but is not asked). The
    same rows `waiting_sessions` returns, from the tenant's shared domains, minus the caller's own."""
    if not valid_ctx(ctx):
        return []
    rules, roles = access_rules(), roles_of(ctx)
    approver_in = [d for d in sorted(rules.domains | rules.flagged_domains) if rules.may_share(d) and domain in (None, d) and rules.standing(d, roles) == "approver"]
    if not approver_in:
        return []
    whole = [d for d in approver_in if rules.shares(d)]
    flagged = [d for d in approver_in if not rules.shares(d)]
    rows = await session_store.get().list_waiting_shared(ctx["tenant"], whole, limit, flagged_domains=flagged)
    return [{**row, "shared": True} for row in rows if row["principal"] != ctx["principal"]]


class SessionBusyError(Exception):
    """A turn is running on the conversation, so it cannot be deleted now (`ErrorCode.THREAD_BUSY` at the API)."""


async def delete_session(ctx: SecurityCtx | None, thread_id: str, domain: str = "ecorp") -> bool:
    """Deletes one of the caller's own conversations: its checkpoints, its ratings, its answers' trails, its suggested facts and its row in the session directory (PRODUCTION_REVIEW.md R11, the owner's side of
    `retention.py`). `False` when there is no such conversation for this tenant, person and domain, which reads the same as an unknown id: another person's
    thread is never confirmed to exist. Raises `SessionBusyError` while a turn holds the conversation's lock.

    Ownership is checked FIRST: the checkpointer has no tenant, person or domain to scope by, so nothing may reach `delete_thread` for an id that
    `session_belongs_to` did not clear. Checkpoints go before the row, so a failure between the two leaves a row the owner can delete again.

    A message sent in the moments between the busy check and the delete would run on a conversation whose checkpoints were just deleted: it starts a new one
    under the same id. The lock is the workers' to take, so this route does not hold it; the window is those moments, not the turn."""
    if not valid_ctx(ctx) or not await session_belongs_to(ctx, thread_id, domain):
        return False
    if await turn_queue.get().is_thread_busy(thread_id):
        raise SessionBusyError(thread_id)
    await checkpointing.get().delete_thread(thread_id)
    await feedback_store.get().delete_thread(ctx["tenant"], ctx["principal"], thread_id)  # their ratings and comments go with the conversation
    await answer_trails.get().delete_thread(ctx["tenant"], thread_id)
    await memory_suggestion_store.get().delete_thread(ctx["tenant"], thread_id)
    await session_store.get().delete(ctx["tenant"], ctx["principal"], thread_id, domain)
    return True
