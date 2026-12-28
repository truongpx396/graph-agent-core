"""The chat endpoints: run a turn, resume or cancel one, and read a caller's past sessions.

This process never runs the graph. A turn is published onto a Redis Stream and a separate
`agent_worker.py` process (pattern 43, app/adapters/outbound/redis/queue.py) runs it and publishes events back,
which `_queued_sse_response` relays as SSE — so the SSE-serving tier and the executing tier scale
independently. Every endpoint here is queue-backed except the session reads, and all of them take
the caller from `get_ctx` and the domain from `get_domain` (app/adapters/inbound/api/deps.py).

Authorization for send, resume and cancel is `_require_access`, checked BEFORE anything
is enqueued or any Redis key is written; the worker does not repeat it. A conversation is its owner's, except in a domain the operator declared shared, where
the roles on the caller's verified identity may also let them read it, continue it or answer its approvals (specs/031, `app/core/session_access.py`).
"""
import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from app.adapters.inbound.api.deps import get_ctx, get_domain
from app.adapters.inbound.api.events import ChatEvent, EventStreamResponse
from app.adapters.inbound.api.run_card import mail_of_run, mail_subjects, trace_url
from app.adapters.inbound.api.schemas import (
    AnswerTrail,
    CancelRequest,
    ChatRequest,
    CompactRequest,
    ContextUsage,
    ErrorResponse,
    FeedbackRequest,
    LiveTurn,
    PendingApproval,
    PlaybookProgress,
    ResumeRequest,
    SessionBusyResponse,
    SessionMessage,
    SessionSummary,
    WaitingApproval,
)
from app.agent.runtime import feedback, inbox, sessions
from app.agent.runtime.context_usage import get_context_usage
from app.agent.runtime.playbook import get_playbook_progress
from app.agent.runtime.stream import (
    answer_refusal,
    get_pending_approval,
    get_session_messages,
)
from app.agent.runtime.trails import open_trail, trails_by_message
from app.core import log_context, metrics
from app.core.config import (
    CHAT_FIRST_RESPONSE_DEADLINE_SECONDS,
    CHAT_SUBMIT_DEDUP_TTL_SECONDS,
    SSE_KEEPALIVE_SECONDS,
    settings,
)
from app.core.errors import ErrorCode, ErrorEnvelope
from app.core.security import SecurityCtx
from app.core.session_access import Action, Decision, allow, told_to
from app.core.system_runs import THREAD_PREFIX
from app.ports.outbound.jobs import RESULTS_STREAM_TTL_SECONDS, turn_queue

router = APIRouter()
logger = logging.getLogger(__name__)

# What the document says of every route here: the body is a stream of events, and the schema is that of ONE event (events.py).
_EVENT_STREAM: dict[str, Any] = {
    "response_class": EventStreamResponse,
    "responses": {
        200: {
            "description": "A server-sent event stream: an `id: <position>` line and a `data: <event>` line per frame, until one terminal event (`done`, `error` or `approval_required`), with `: keepalive` comments while it is silent. The `X-Request-Id` response header names the job: if the connection drops, `GET /chat/stream/{request_id}` with `Last-Event-ID` reads on. The schema is that of one event.",
            "model": ChatEvent,
        }
    },
}


async def _sse_frames(events: AsyncIterator[tuple[str, dict[str, Any]]], keepalive_seconds: float, principal: str = "") -> AsyncIterator[str]:
    """One SSE frame per event, `id: <results-stream entry id>` then `data: <json>`, and an SSE comment (`: keepalive`) whenever `keepalive_seconds` pass with
    nothing to send. The id is what a client sends back as `Last-Event-ID` to read on from where it stopped. The keepalive is for proxies and load balancers
    that close a connection that carries no bytes, while a tool runs (up to 45 s for a subagent) or a worker is slow to take the job. Standard SSE parsers
    ignore comments and unknown fields; the two clients in this repository skip what they do not recognise too.

    The pending read is never cancelled to send a keepalive: it is waited on with a timeout and picked up again, so no event is lost and none is read twice."""
    pending = asyncio.ensure_future(anext(events))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=keepalive_seconds)
            if not done:
                yield ": keepalive\n\n"
                continue
            try:
                entry_id, event = pending.result()
            except StopAsyncIteration:
                break
            yield f"id: {entry_id}\ndata: {json.dumps(told_to(principal, event))}\n\n"
            pending = asyncio.ensure_future(anext(events))
    finally:
        pending.cancel()  # a client that went away: stop the read. Its exception, if any, is not ours to report
        pending.add_done_callback(lambda task: task.cancelled() or task.exception())


def _queued_sse_response(
    request_id: str,
    *,
    principal: str = "",
    first_event_deadline_seconds: float = CHAT_FIRST_RESPONSE_DEADLINE_SECONDS,
    after: str = "0",
    keepalive_seconds: float = SSE_KEEPALIVE_SECONDS,
) -> StreamingResponse:
    """Shared by every queue-backed endpoint below (new turn, resume, cancel, and a re-read of a turn): relay one job's results stream as
    SSE frames.

    The response carries the job's id in `X-Request-Id`, and each frame its position in `id:`. A client whose connection drops mid-answer reads the rest with
    `GET /chat/stream/{request_id}` and `Last-Event-ID` (PRODUCTION_REVIEW.md R13): the turn runs on a worker and its events stay in Redis for
    `RESULTS_STREAM_TTL_SECONDS`, so a dropped connection used to lose the rest of an answer that was still being computed, and paid for.

    It deliberately does NOT delete the results stream on a terminal event (an earlier version did). Real bug,
    found by a test of `POST /chat/stream/queued`'s submission dedup (`claim_or_get_existing_submission`): on
    a dedup HIT, two independent callers can legitimately read the SAME `request_id`'s stream, one starting
    well after the other. Eager deletion assumed one reader per `request_id`, so whichever saw the terminal
    event first deleted the stream out from under the other, which then read an empty stream forever (a real
    client would time out; the hermetic test, using a non-blocking fake Redis, hung outright).
    `RESULTS_STREAM_TTL_SECONDS` already bounds a stream's life (`streams.py::publish_result` refreshes it on
    every write); relying on that costs a few minutes of idle Redis memory per turn and stays correct when a
    second reader arrives any time before the TTL.

    `first_event_deadline_seconds` (`queue.py::read_results`'s param) bounds only the wait for the first event a
    WORKER publishes to this `request_id`'s stream (the `queued` status is written here, with the job). It closes a real hang when no worker will ever publish
    (no agent-worker for this domain, or a dedup claim left pointing at a request_id whose publish failed, see
    `chat_stream_queued`'s compensating delete below). A slow-but-alive turn is unaffected: the bound clears
    when the worker's first event arrives. A job given up on this way is withdrawn: it never runs.

    `principal` is who reads it, for `told_to`; without one nobody is told an account-bound pause is theirs.
    """
    events = turn_queue.get().read_results_from(request_id, after=after, first_event_deadline_seconds=first_event_deadline_seconds)
    return StreamingResponse(
        _sse_frames(events, keepalive_seconds, principal),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx buffering if behind a proxy
            "X-Request-Id": request_id,
        },
    )


async def _require_access(
    ctx: SecurityCtx, thread_id: str, domain: str, action: Action, *, claim_with: str | None = None
) -> Decision:
    """404 unless `ctx` may do `action` to `thread_id` under `domain`: it owns it, or the operator declared the domain shared and the caller's verified roles allow
    the action (`sessions.authorize`). The refusal is the same one the GET endpoints give, so a caller can't tell "someone else's" from "doesn't exist" from "not
    allowed to".

    A conversation's state (checkpoint, cancel flag, thread lock, submission-
    dedup key) is keyed by `thread_id` alone and the id is client-supplied, so
    this check is the whole authorization boundary for send, resume and cancel
    — the worker does not repeat it. It runs BEFORE anything is enqueued or
    any Redis key is written: `/chat/cancel` writes the cancel flag itself, and
    the submission-dedup claim is keyed without a caller, so a check placed
    after either would already have leaked or acted.

    `claim_with` is set only by a send, which may create a new conversation:
    the first claimant of an id owns it (the message becomes the session
    title). Resume and cancel only ever act on an existing one, so they
    verify without claiming. A `telegram:`-prefixed id is claimable only by the
    caller it names (`telegram:<principal>:<chat>`, what the Telegram channel
    sends): another caller can never squat a Telegram chat's conversation before
    its owner writes — see `sessions.TELEGRAM_THREAD_PREFIX`. A send that finds the id
    already owned by someone else is not refused yet: in a shared domain a teammate's role may allow it.
    """
    log_context.add(thread_id=thread_id)  # every send, resume, cancel and re-read comes through here, refused or not
    prefix = sessions.TELEGRAM_THREAD_PREFIX
    # A system run's thread id is derived from its event (`app/core/system_runs.py`), so anyone who knows the event could name it first: no caller claims one here, only
    # `POST /v1/system-runs` creates it (specs/032).
    claimable = (not thread_id.startswith(prefix) or thread_id.startswith(f"{prefix}{ctx['principal']}:")) and not thread_id.startswith(THREAD_PREFIX)
    if claim_with is not None and claimable and await sessions.claim_session(ctx, thread_id, claim_with, domain):
        return allow("owner", "owner")
    decision = await sessions.authorize(ctx, thread_id, domain, action)
    if not decision.allowed:
        raise HTTPException(status_code=404, detail="session not found")
    return decision


@router.post("/chat/stream/queued", tags=["chat"], **_EVENT_STREAM)
async def chat_stream_queued(
    req: ChatRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)
) -> StreamingResponse:
    """Same SSE event vocabulary an in-process `astream_events_turn` would
    produce (token, tool_start, tool_end, retry, compacted, citations,
    followups, usage, system_note, approval_required, error, done), after a
    `status` event for `queued` (written here, with the job) and one for
    `started` (the worker that took it). But this process never runs the graph
    itself — it publishes the turn onto a shared Redis Stream and streams
    back whatever a separate `agent_worker.py` process publishes to this
    turn's results stream (pattern 43, app/adapters/outbound/redis/queue.py).

    This makes the SSE-serving tier and agent-executing tier independently
    scalable: more `uvicorn` processes scale concurrent SSE connections,
    more `agent_worker.py` processes scale concurrent turns. Needs at least
    one worker running (`make agent-worker`) to ever produce a reply.

    A real `approval_required` pause here IS actionable (the worker no
    longer auto-declines it), resumed via `POST /chat/resume` below.

    `domain` (`X-Domain` header, see `get_domain`) picks which domain's
    requests stream this is published onto — only a worker serving that
    domain (`AGENT_WORKER_DOMAINS`) reads it, letting one API process serve
    every running domain.

    Deduplicated against an identical (`thread_id`, `message`, `images`)
    resubmission within `CHAT_SUBMIT_DEDUP_TTL_SECONDS`
    (`queue.py::claim_or_get_existing_submission`) — a client's own retry
    of this exact call reuses the first attempt's `request_id` and SSE
    stream rather than publishing (and running) a second, independent
    turn. See that function's own docstring for why the thread lock alone
    doesn't already cover this.
    """
    await _require_access(ctx, req.thread_id, domain, Action.SEND, claim_with=req.message)
    # A replay key names the attempt (a channel that is redelivered its input: GRAPH_PATTERNS.md 89). Its claim lasts as long from the first request
    # as an unread results stream does, so a hit never finds a stream that expired under a live claim. Without one, identical content
    # AND identical strictness in a short window is the same attempt: a repeat that asks for read-only or for approvals must not be handed the
    # turn that had neither, nor a normal one the autonomous turn before it. Both claims are scoped to `thread_id`, which the check above made this caller's.
    if req.replay_key is not None:
        digest = hashlib.sha256(json.dumps(["replay", req.replay_key]).encode()).hexdigest()
        claim_ttl = RESULTS_STREAM_TTL_SECONDS
    else:
        digest = hashlib.sha256(json.dumps([req.message, req.images or [], req.require_approval, req.read_only, req.autonomous]).encode()).hexdigest()
        claim_ttl = CHAT_SUBMIT_DEDUP_TTL_SECONDS
    candidate_request_id = uuid.uuid4().hex
    request_id, is_new = await turn_queue.get().claim_or_get_existing_submission(
        thread_id=req.thread_id,
        digest=digest,
        request_id=candidate_request_id,
        ttl_seconds=claim_ttl,
    )
    log_context.add(request_id=request_id)  # from here on, the job's id: what the worker logs and the client is given
    if is_new:
        try:
            await turn_queue.get().publish_request(
                request_id=request_id,
                text=req.message,
                thread_id=req.thread_id,
                ctx=ctx,
                domain=domain,
                require_approval=req.require_approval,
                images=req.images or None,
                unattended=req.unattended,
                read_only=req.read_only,
                autonomous=req.autonomous,
            )
        except Exception:
            # The claim above already landed — left as-is, it points at a
            # request_id no job was ever published under, so any retry
            # within CHAT_SUBMIT_DEDUP_TTL_SECONDS would get is_new=False
            # and stream a results stream nobody will ever write to.
            # Release it so a retry claims fresh instead.
            await turn_queue.get().release_submission_claim(thread_id=req.thread_id, digest=digest)
            raise
    return _queued_sse_response(request_id, principal=ctx["principal"])


@router.get(
    "/chat/stream/{request_id}",
    tags=["chat"],
    response_class=EventStreamResponse,
    responses={
        200: _EVENT_STREAM["responses"][200],
        404: {"description": "No such stream for the caller: the id is unknown, its results have expired, or it belongs to another person (all the same answer)."},
    },
)
async def chat_stream_reread(
    request_id: str,
    last_event_id: Annotated[
        str | None,
        Header(alias="Last-Event-ID", pattern=r"^\d+-\d+$", description="The `id:` of the last frame the client received; only later events are sent. Omit to read from the start."),
    ] = None,
    ctx: SecurityCtx = Depends(get_ctx),
    domain: str = Depends(get_domain),
) -> StreamingResponse:
    """Read a turn's events again, from where a dropped connection stopped (PRODUCTION_REVIEW.md R13). `request_id` is the `X-Request-Id` of the response that
    dropped; `Last-Event-ID` is the `id:` of the last frame it delivered. The events stay for `RESULTS_STREAM_TTL_SECONDS` after the last one.

    The results stream carries no owner, so the publisher stored the conversation each request id belongs to, and the caller must own THAT conversation
    (`sessions.authorize`, the same boundary as every other route here). An unknown, expired or someone else's id are one 404."""
    thread_id = await turn_queue.get().thread_of_request(request_id)
    if thread_id is None or not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="stream not found")
    return _queued_sse_response(request_id, principal=ctx["principal"], after=last_event_id or "0")


@router.post(
    "/chat/resume",
    tags=["chat"],
    response_class=EventStreamResponse,
    responses={
        200: _EVENT_STREAM["responses"][200],
        403: {"model": ErrorResponse, "description": "`approval_owner_only`: a call would act through somebody else's personal account, and only they may approve or reject it."},
    },
)
async def chat_resume(
    req: ResumeRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)
) -> Response:
    """Continue a turn paused at human_approval — the HTTP counterpart to
    `astream_events_resume`. Always routed through the same Redis queue as a
    new turn (pattern 43), not run in-process: a resume can execute a real
    tool call and run more LLM turns, so handling it in the SSE-serving tier
    would reintroduce the work `POST /chat/stream/queued` exists to move
    off. Any worker in `domain`'s own pool can pick this up — the shared
    checkpoint lives in Postgres, not a worker's process memory. `domain`
    must match the original turn's (the caller is expected to keep sending
    the same `X-Domain` for a given thread_id).

    `approval_id` names the pause being answered (`approval_required`'s, or `pending_approval`'s). If another pause is waiting by the time a worker
    takes the job, nothing runs and the stream says `approval_superseded`.

    `ctx` is re-supplied here, not reused from the original pause — see
    `astream_events_resume`'s own docstring for why. It must belong to the
    conversation's owner, or an approver of a shared conversation (specs/031): `_require_access` is checked first, so
    approving, rejecting or running another caller's paused action is a 404 unless a role the front door verified allows it. A reader never may.

    A pause on a call that would act through somebody's personal account is that person's to answer: anyone else who may answer this conversation's
    approvals gets a 403, for approving and rejecting alike (specs/038 US7). `POST /chat/cancel` still stops it. The worker asks again before it resumes.
    """
    decision = await _require_access(ctx, req.thread_id, domain, Action.RESUME)
    not_theirs = answer_refusal(await get_pending_approval(req.thread_id), ctx)
    if not_theirs is not None:
        return JSONResponse(not_theirs.to_dict(), status_code=403)
    request_id = uuid.uuid4().hex
    log_context.add(request_id=request_id)
    # The one record of who answered a pause (specs/026 FR-008): the line carries the tenant and person, which name the platform when one answered, and `basis` says
    # whether they own the conversation or an approver role let them answer it (specs/031).
    logger.info("approval_answered", extra={"approved": req.approved, "approval_id": req.approval_id, "basis": decision.basis})
    await turn_queue.get().publish_resume_request(
        request_id=request_id,
        thread_id=req.thread_id,
        approved=req.approved,
        ctx=ctx,
        domain=domain,
        approval_id=req.approval_id,
    )
    return _queued_sse_response(request_id, principal=ctx["principal"])


@router.post("/chat/compact", tags=["chat"], **_EVENT_STREAM)
async def chat_compact(
    req: CompactRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)
) -> StreamingResponse:
    """Summarize a conversation's earlier turns now (what a person types `/compact` for), keeping the latest exchange word for word. The same
    summary the agent makes on its own once a history grows past its budget (GRAPH_PATTERNS.md pattern 133).

    Events: `status`, then `compacted`, a `system_note` and `done`; or a `system_note` and `done` when only one exchange is there; or one `error`,
    with the conversation unchanged (`pending_approval`, `thread_busy`, a spend limit, a summary that could not be made). It spends a model call,
    so the front door limits it as a turn.

    Queued like a turn, never run here: it writes the thread, so it needs the conversation's lock, which only a worker takes.
    """
    await _require_access(ctx, req.thread_id, domain, Action.SEND)
    request_id = uuid.uuid4().hex
    log_context.add(request_id=request_id)
    await turn_queue.get().publish_compact_request(request_id=request_id, thread_id=req.thread_id, ctx=ctx, domain=domain)
    return _queued_sse_response(request_id, principal=ctx["principal"])


@router.post("/chat/cancel", tags=["chat"], **_EVENT_STREAM)
async def chat_cancel(
    req: CancelRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)
) -> StreamingResponse:
    """Stop a turn, whichever of two states it's in — two independent
    mechanisms fire unconditionally (each a no-op if it doesn't apply):

    1. Actively streaming — a new turn, or the run that follows an approval
       (`"resume"`): sets a short-lived Redis flag
       (`queue.py::set_cancel_flag`) the worker running that turn polls
       between graph events (`app/agent/runtime/core.py`'s `cancel_check`) — its own
       results stream gets the terminal "cancelled" event directly. Keyed
       by thread_id alone; domain is irrelevant since the worker polls the
       flag directly.
    2. Paused at human_approval: publishes a `"cancel"` job (pattern 36's
       `cancel_run`, over `domain`'s own queue) — picked up by any worker in
       that domain's pool.

    This endpoint's own SSE response is the job-2 outcome specifically —
    not a proxy for job-1's effect on the original turn's stream, which the
    caller is expected to already be reading independently.
    """
    # BEFORE the flag: this endpoint writes the flag straight to Redis, keyed by
    # thread id alone, so without the check anyone could stop anyone's turn.
    await _require_access(ctx, req.thread_id, domain, Action.CANCEL)
    await turn_queue.get().set_cancel_flag(req.thread_id)
    request_id = uuid.uuid4().hex
    log_context.add(request_id=request_id)
    await turn_queue.get().publish_cancel_request(
        request_id=request_id, thread_id=req.thread_id, ctx=ctx, domain=domain
    )
    return _queued_sse_response(request_id, principal=ctx["principal"])


# `?domain=*` asks across domains; without it, `X-Domain` picks the one, as on every route about a conversation.
EveryDomain = Annotated[Literal["*"] | None, Query(alias="domain", description="`*` for every domain; otherwise the `X-Domain` one.")]
# `?shared=true` adds what other people of the tenant own in a domain the operator declared shared and the caller's roles allow (specs/031). Off by default, so every
# existing client (the CLI, the Telegram and Slack bots) sees exactly what it saw before.
IncludeShared = Annotated[bool, Query(alias="shared", description="Also list other people's conversations in a shared domain that the caller's roles allow them to open (or answer).")]


@router.get("/chat/sessions", response_model=list[SessionSummary], tags=["sessions"])
async def chat_sessions(
    ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain), every_domain: EveryDomain = None, *, include_shared: IncludeShared = False
) -> list[SessionSummary]:
    """This caller's own past conversation threads, most recently active
    first — the session switcher's list. Scoped to tenant+principal+domain,
    never tenant alone: a session belongs to whoever started it, same axis
    as Policy.lower's memory scoping (pattern 49 added the domain part), so
    switching domains in the web UI also switches which sessions list. With `?shared=true`, also the team's conversations the caller's roles let them
    open in a domain the operator declared shared, each saying what the caller may do (`can_send`, `can_approve`)."""
    scope = None if every_domain else domain
    own = await sessions.list_sessions(ctx, scope)
    if include_shared:
        shared = [{k: v for k, v in row.items() if scope is None or k != "domain"} for row in await sessions.shared_sessions(ctx, scope)]  # `domain` only when asked across domains, as for the rest
        own = sorted([*own, *shared], key=lambda row: row["last_active_at"], reverse=True)
    subjects = await mail_subjects(ctx, [(row["thread_id"], row["title"], row.get("domain") or domain) for row in own if row.get("system_run")])
    return [{**row, "mail_subject": subjects[row["thread_id"]]} if row["thread_id"] in subjects else row for row in own]  # type: ignore[misc]  # response_model coerces dict -> SessionSummary at the HTTP boundary; a direct Python call (see tests/adapters/inbound/api/test_api.py) intentionally gets the raw dicts back


@router.get("/chat/approvals", response_model=list[WaitingApproval], tags=["sessions"])
async def chat_approvals(
    ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain), every_domain: EveryDomain = None, *, include_shared: IncludeShared = False
) -> list[WaitingApproval]:
    """The caller's own conversations that are waiting for a person, in this domain or every one. Scoped to tenant and person like the session
    list. One call reads at most `CHAT_APPROVALS_SCAN_LIMIT` of the conversations marked as possibly waiting. With `?shared=true`, also the pauses of other people's
    conversations in a shared domain, when the caller holds an approver role: those are the ones they may answer (each says `shared`)."""
    waiting = await inbox.pending_approvals(ctx, None if every_domain else domain, include_shared=include_shared)
    subjects = await mail_subjects(ctx, [(row["thread_id"], row["session_title"], row["domain"]) for row in waiting])
    return [{**row, "mail_subject": subjects[row["thread_id"]]} if row["thread_id"] in subjects else row for row in waiting]  # type: ignore[misc]  # response_model coercion, as above


@router.post(
    "/chat/feedback",
    status_code=204,
    response_class=Response,
    tags=["chat"],
    responses={404: {"description": "No such session for the caller (another person's session reads the same as an unknown one)."}},
)
async def chat_feedback(req: FeedbackRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> Response:
    """Rate one answer, thumbs up or down, with an optional comment (PRODUCTION_REVIEW.md R28). Advisory: it is counted, stored, and put on the answer's Langfuse trace as
    the `user-feedback` score with its comment, for a reviewer; nothing the agent does depends on it.

    The conversation must be the caller's (`session_belongs_to`, as on every route about a thread); another person's reads as not found. The answer is identified by its
    `message_id`, else its `message_index` (the transcript's own numbering), else the `request_id` the response carried in `X-Request-Id`; only the first two can reach a
    trace. Rating the same answer again replaces the earlier rating and is not counted twice."""
    recorded = await feedback.record_answer_feedback(
        ctx,
        req.thread_id,
        domain,
        rating=req.rating,
        comment=req.comment,
        request_id=req.request_id,
        message_index=req.message_index,
        message_id=req.message_id,
    )
    if not recorded:
        raise HTTPException(status_code=404, detail="session not found")
    return Response(status_code=204)


@router.delete(
    "/chat/sessions/{thread_id}",
    status_code=204,
    response_class=Response,
    tags=["sessions"],
    responses={
        404: {"description": "No such session for the caller (another person's session reads the same as an unknown one)."},
        409: {"model": SessionBusyResponse, "description": "`thread_busy`: a turn is running on this session. Try again when it has finished or been cancelled."},
    },
)
async def chat_delete_session(thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> Response:
    """Delete one of the caller's own sessions: its saved conversation (every checkpoint) and its entry in the session list.

    `session_belongs_to` is checked first, as on the GET routes, and is the whole authorization boundary: the saved conversation has no tenant, person or
    domain of its own. A session with a turn running on it is refused (409, `thread_busy`) rather than pulled out from under the turn; one paused at an
    approval is deleted, and the approval can no longer be given. A message sent on the id afterwards starts a new conversation. This does not remove the
    copies of the text that Langfuse or the gateway's logs may hold."""
    try:
        found = await sessions.delete_session(ctx, thread_id, domain)
    except sessions.SessionBusyError:
        busy = ErrorEnvelope(ErrorCode.THREAD_BUSY, "A turn is running on this conversation. Try again when it has finished.")
        return JSONResponse(busy.to_dict(), status_code=409)
    if not found:
        raise HTTPException(status_code=404, detail="session not found")
    return Response(status_code=204)


@router.get("/chat/sessions/{thread_id}/messages", response_model=list[SessionMessage], response_model_exclude_none=True, tags=["sessions"])
async def chat_session_messages(
    thread_id: str,
    limit: Annotated[int | None, Query(ge=1, le=500, description="Return only the last this many messages (of those before `before`). Omit for the whole transcript.")] = None,
    before: Annotated[int | None, Query(ge=0, description="Return only messages whose `index` is smaller than this: the cursor for the page before the one just read.")] = None,
    ctx: SecurityCtx = Depends(get_ctx),
    domain: str = Depends(get_domain),
) -> list[SessionMessage]:
    """One session's transcript, for the switcher to replay (a page of it with `limit` and `before`). `sessions.authorize` (read)
    is checked FIRST and is the entire authorization boundary — the shared
    Postgres checkpointer `get_session_messages` reads has no tenant/
    principal/domain of its own to scope by, so skipping this would let any
    caller read any thread_id's transcript by guessing ids. `domain` must
    match too, extending the same check to a third axis. An answer carries this person's own rating of it, when they gave one, and its trail: what it showed
    while it ran (CHANNEL_PATTERNS.md 167)."""
    if not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="session not found")
    messages = await get_session_messages(thread_id, limit=limit, before=before)
    ratings = await feedback.ratings_by_message(ctx, thread_id)
    trails = await trails_by_message(ctx, thread_id)
    for message in messages:
        if rating := ratings.get(message.get("message_id", "")):
            message["rating"] = rating
        if (start := message.get("start")) is not None and (item := await mail_of_run(ctx, domain, start["reference"])) is not None:
            start["mail"] = item
        if start is not None and start.get("trace_id") and (link := trace_url(settings.langfuse_public_url, start["trace_id"])):
            start["trace_url"] = link
        if (trail := trails.get(message.get("message_id", ""))) is not None:
            try:
                message["trail"] = AnswerTrail.model_validate(trail)
            except ValidationError:
                # A row an older or newer build wrote in another shape: that answer is shown without its steps, and the transcript still opens.
                metrics.agent_answer_trail_failed_total.labels(op="read").inc()
    return messages  # type: ignore[return-value]  # same response_model coercion note as chat_sessions above


@router.get("/chat/sessions/{thread_id}/context", response_model=ContextUsage, tags=["sessions"])
async def chat_session_context(thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> ContextUsage:
    """What one session takes of the context window, by part (GRAPH_PATTERNS.md pattern 13), and what it has used. Counts only, no content.
    Same `sessions.authorize` (read) boundary as `.../messages`, for the same reason."""
    if not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="session not found")
    return await get_context_usage(thread_id, ctx)  # type: ignore[return-value]  # same response_model coercion note as chat_sessions above


@router.get("/chat/sessions/{thread_id}/pending_approval", response_model=PendingApproval | None, tags=["sessions"])
async def chat_session_pending_approval(
    thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)
) -> PendingApproval | None:
    """Lets the session switcher re-show the approve/reject UI for a thread
    that's still paused at human_approval, instead of it looking idle —
    the web client calls this alongside .../messages on every switch
    (web/src/features/sessions/openSession.ts). Same `sessions.authorize` (read) boundary as
    that endpoint, and for the same reason (get_pending_approval itself
    has no tenant/principal/domain of its own to check)."""
    if not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="session not found")
    pending = await get_pending_approval(thread_id)
    if pending is not None and (trail := await open_trail(ctx, thread_id)) is not None:
        try:
            pending["trail"] = AnswerTrail.model_validate(trail)
        except ValidationError:
            # A row an older or newer build wrote in another shape: the pause is shown without its steps.
            metrics.agent_answer_trail_failed_total.labels(op="read").inc()
    if pending is not None:
        pending = told_to(ctx["principal"], pending)
    return pending  # type: ignore[return-value]  # same response_model coercion note as chat_sessions above


@router.get("/chat/sessions/{thread_id}/live", response_model=LiveTurn | None, tags=["sessions"])
async def chat_session_live(thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> LiveTurn | None:
    """The turn a worker is running in this conversation now, so someone who did not start it can watch it (pattern 165): a system run's request id goes
    to the pipeline that started it, and the team saw nothing until it ended. Null when nothing is running, and while a job still waits in the queue
    (a read from the start of an unworked stream would withdraw it). Same `sessions.authorize` (read) boundary as `.../messages`, and the stream it names
    checks the same again."""
    if not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="session not found")
    turn = await turn_queue.get().turn_in_flight(thread_id)
    return LiveTurn(request_id=turn.request_id) if turn is not None and turn.running else None


@router.get("/chat/sessions/{thread_id}/steps", response_model=PlaybookProgress | None, tags=["sessions"])
async def chat_session_steps(thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> PlaybookProgress | None:
    """How far the conversation's playbook has got, step by step (docs/CHANNEL_PATTERNS.md 166). Null when it follows none. Step titles and tool names
    only, from the skill on disk: nothing anyone wrote in the conversation. Same `sessions.authorize` (read) boundary as `.../messages`."""
    if not (await sessions.authorize(ctx, thread_id, domain, Action.READ)).allowed:
        raise HTTPException(status_code=404, detail="session not found")
    in_flight = await turn_queue.get().turn_in_flight(thread_id) is not None
    return await get_playbook_progress(thread_id, domain, in_flight=in_flight)  # type: ignore[return-value]  # same response_model coercion note as chat_sessions above
