"""System runs, the runtime half (specs/032, docs/ACCESS_PATTERNS.md 143 to 145, constitution 5.0.0 Principle II).

A deployment's own pipeline (a mail watcher) starts an agent turn with no person asking. The pipeline is a client of the API like any other: it calls
`POST /v1/system-runs` as a service account, the API publishes the turn (the only producer of the queue), and a worker runs it on the ATTENDED path, so a write PAUSES for
an approver of the domain instead of being declined. What this module decides, in order:

1. May this caller start one: the operator's roles and domains, never a platform's user, never a runner that could also answer (`StartRules.refusal`).
2. Is the event well formed: a playbook that is one of the domain's own skills, a reference of plain characters, labels from the closed vocabulary.
3. Has this event started a run already: the thread id is derived from (tenant, domain, playbook, reference), so a redelivered event finds its run and starts nothing.
4. Is the tenant under its caps: runs started in the last hour, runs in progress or paused.
5. Then, and only then: claim the conversation FLAGGED as the team's (so people with a role in the domain may open it and nobody else), and publish a turn whose first
   message the server built from the closed form (`app/core/system_runs.py`). Nothing the event's source wrote is in it.

The pause is posted to the tenant's team channel (`announce_pause`), the approvers see it in their list (`sessions.waiting_shared_sessions`), and a pause nobody answers
is cancelled by `system_run_expiry`, never approved.
"""
import hashlib
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.agent.runtime import sessions
from app.agent.tools.skill_catalog import get_skills
from app.core import log_context, metrics
from app.core.config import settings
from app.core.security import SecurityCtx, roles_of
from app.core.system_runs import (
    StartRules,
    clean_labels,
    first_message,
    thread_id_for,
    title_for,
    valid_playbook,
    valid_ref,
)
from app.ports.outbound.jobs import RESULTS_STREAM_TTL_SECONDS, turn_queue
from app.ports.outbound.notify import team_channel
from app.ports.outbound.sessions import session_store

logger = logging.getLogger(__name__)

NOTICE_CHANNEL = "team-approvals"
RECENT_WINDOW = timedelta(hours=1)


class SystemRunRefusedError(Exception):
    """A start the rules refuse. `status` is the HTTP status the API answers with and `reason` a short word from a closed set; neither names a setting's value."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class StartedRun:
    thread_id: str
    request_id: str | None  # the job's id; None when an earlier request started it and this one cannot say which
    started: bool  # False: this event had already started a run, and nothing ran now


def _count(outcome: str) -> None:
    metrics.agent_system_run_total.labels(outcome=outcome).inc()


async def start(
    ctx: SecurityCtx, domain: str, *, playbook: str, ref: str, labels: Sequence[str], autonomous: bool, now: datetime | None = None
) -> StartedRun:
    """Start the run for one event, or report that it already started. Raises `SystemRunRefusedError` for a caller that may not, a malformed event, an unknown playbook or a cap."""
    rules = StartRules.from_settings(settings)
    refusal = rules.refusal(domain, tenant=ctx["tenant"], principal=ctx["principal"], caller_roles=roles_of(ctx), access=sessions.access_rules())
    if refusal is not None:
        _count("not_allowed")
        logger.warning("system_run_refused", extra={"reason": refusal})
        raise SystemRunRefusedError(403, "not_allowed")  # the same answer for every reason: the caller learns nothing about the operator's roles
    cleaned = clean_labels(labels)
    if cleaned is None or not valid_playbook(playbook) or not valid_ref(ref):
        raise SystemRunRefusedError(422, "invalid_event")
    skill = get_skills().get(playbook)
    if skill is None or (skill.domains is not None and domain not in skill.domains):
        _count("unknown_playbook")
        raise SystemRunRefusedError(422, "unknown_playbook")

    tenant = ctx["tenant"]
    thread_id = thread_id_for(tenant, domain, playbook, ref)
    log_context.add(thread_id=thread_id)
    store = session_store.get()
    if await store.find(tenant, thread_id, domain) is not None:
        return _duplicate(ctx, thread_id, playbook, ref, request_id=None)

    moment = now or datetime.now(UTC)
    if await store.count_team_runs(tenant, since=moment - RECENT_WINDOW) >= rules.max_per_hour:
        _count("too_many_recent")
        raise SystemRunRefusedError(429, "too_many_recent")
    if await store.count_team_runs(tenant, waiting_only=True) >= rules.max_open:
        _count("too_many_open")
        raise SystemRunRefusedError(429, "too_many_open")

    # Two deliveries of one event at the same moment both read "no such thread" above: the queue's own atomic claim, keyed by the thread, lets exactly one go on.
    digest = hashlib.sha256(b"system-run").hexdigest()
    request_id, is_new = await turn_queue.get().claim_or_get_existing_submission(
        thread_id=thread_id, digest=digest, request_id=uuid.uuid4().hex, ttl_seconds=RESULTS_STREAM_TTL_SECONDS
    )
    if not is_new:
        return _duplicate(ctx, thread_id, playbook, ref, request_id=request_id)
    try:
        if not await sessions.claim_session(ctx, thread_id, title_for(playbook, ref), domain, shared=True, labels=cleaned):
            await turn_queue.get().release_submission_claim(thread_id=thread_id, digest=digest)
            return _duplicate(ctx, thread_id, playbook, ref, request_id=None)  # the id is someone else's: nothing of theirs is touched or confirmed
        run_autonomous = rules.autonomous(domain, asked=autonomous)
        await turn_queue.get().publish_request(
            request_id=request_id,
            text=first_message(playbook, ref, cleaned),
            thread_id=thread_id,
            ctx=ctx,
            domain=domain,
            autonomous=run_autonomous,
        )
    except Exception:
        # Whatever landed above is given back, so a redelivery of the event starts it afresh instead of finding a conversation no job will ever run.
        await turn_queue.get().release_submission_claim(thread_id=thread_id, digest=digest)
        await store.delete(tenant, ctx["principal"], thread_id, domain)
        raise
    _count("started")
    logger.info(
        "system_run_started",
        extra={"playbook": playbook, "ref": ref, "labels": ",".join(cleaned), "autonomous": run_autonomous, "request_id": request_id},
    )
    return StartedRun(thread_id=thread_id, request_id=request_id, started=True)


def _duplicate(ctx: SecurityCtx, thread_id: str, playbook: str, ref: str, *, request_id: str | None) -> StartedRun:
    _count("duplicate")
    logger.info("system_run_duplicate", extra={"playbook": playbook, "ref": ref, "thread_id": thread_id})
    return StartedRun(thread_id=thread_id, request_id=request_id, started=False)


async def announce_pause(ctx: SecurityCtx, thread_id: str, domain: str) -> bool:
    """Tell the tenant's team channel that a team run is waiting for an approver, instead of the owner's own channel: the owner is a service account with nobody behind it.
    True when the conversation is a team run and the notice was posted (the post never raises: `TeamChannel`), False for any other conversation, which is left to the
    person-level hint (`approval_hints.announce`). The text is the server-built title (the playbook and the reference) and the domain: nothing the event's source wrote."""
    if not sessions.access_rules().may_share(domain):
        return False  # no run can exist here: no lookup
    found = await session_store.get().find(ctx["tenant"], thread_id, domain)
    if found is None or not found.shared:
        return False
    await team_channel.get().post(
        NOTICE_CHANNEL,
        f"A team run is waiting for an approver in {domain}: {found.title}. Open it in the web client, under Needs you, to read what it wants to do and answer.",
        tenant=ctx["tenant"],
        domain=domain,
        thread_id=thread_id,
    )
    return True


# What a stopped run's notice says, by the reason its row records (`stream.stop_reason`). `cancelled` is absent on purpose: a person pressed stop and knows.
STOP_WORDS = {"timeout": "it ran out of time", "error": "it failed"}


async def announce_stopped(ctx: SecurityCtx, thread_id: str, domain: str, reason: str) -> bool:
    """Tell the tenant's team channel that a team run ended before it finished, as a critical notice (RUNTIME_PATTERNS.md 163). A run has nobody watching its stream,
    so without this a run that timed out looks like one with nothing to say, and nothing more will happen on its own. True when the conversation is a team run and
    the notice was posted; False for any other conversation (its person saw the error) and for a stop a person asked for. The text is the server-built title."""
    words = STOP_WORDS.get(reason)
    if words is None or not sessions.access_rules().may_share(domain):
        return False
    found = await session_store.get().find(ctx["tenant"], thread_id, domain)
    if found is None or not found.shared:
        return False
    await team_channel.get().post(
        NOTICE_CHANNEL,
        f"A team run stopped before it finished in {domain}: {found.title} ({words}). Nothing more happens on its own: an approver can open it and send a "
        "message to continue it.",
        tenant=ctx["tenant"],
        domain=domain,
        severity="critical",
        thread_id=thread_id,
    )
    return True
