"""Redis Streams consumer: the "agent worker" half of the SSE-service/agent-worker split (GRAPH_PATTERNS.md
pattern 43). Consumer-group delivery hands each request on a domain's stream (`jobs.py::requests_stream_key`)
to exactly one worker, so more workers means more capacity.

## Domains

A process serves the domains in `AGENT_WORKER_DOMAINS` (comma-separated names, or `all`; default `"ecorp"`): it
reads each one's stream and runs a job on THAT domain's graph (its manifest and tools), under one concurrency
budget. The domain of a job is the stream it came from, never a field of the payload: `process_request` binds
it (`runtime/core.py::bind_domain`) around the handler, so the graph, the session row and the ack all follow
it. One domain per process is still a valid deployment (a pool sized or isolated per domain); `app/adapters/inbound/api/main.py`
routes by `X-Domain` either way.

Run with `make agent-worker` (`make agent-worker-all` for every domain); it needs the Redis from `make up` and
is not started by `make up` or `make serve`. Every chat front door (the API, `make chat`, `make telegram`)
needs a worker serving its domain, or its turn gets the "is an agent-worker running for this domain?" error.

## Concurrency

`run()` runs up to `_MAX_CONCURRENCY` turns at once across all its domains (a semaphore-bounded task per job).
Different thread_ids
are safe: a turn holds no in-process state a sibling could corrupt (state is in Postgres via the checkpointer,
`log_context`'s `ContextVar` is copied per task).

The SAME thread_id is not: two jobs would read the same checkpoint as parent and the last commit would
silently win. `process_request` therefore takes `streams.py::acquire_thread_lock` first (across tasks and
replicas) and rejects the loser with `ErrorCode.THREAD_BUSY`.

## Job kinds (`payload["kind"]`, default `"turn"`)

Producers (`queue.py::publish_request`/`publish_resume_request`/`publish_cancel_request`) create the first
three; `"turn_continue"` comes only from this module's reclaim path.
- `"turn"`: a new turn via `astream_events_turn`, with `cancel_check` (polls `streams.py::is_cancelled`) so
  `POST /chat/cancel` can stop it mid-stream.
- `"resume"`: continues a turn paused at `human_approval` via `astream_events_resume`. Any worker can take it
  (the checkpoint is in Postgres); the same `cancel_check` applies, and a flag left from the streaming phase
  is cleared first.
- `"cancel"`: cancels a paused turn via `cancel_run`; a no-op if the turn was streaming (that is the
  cancel-flag path).
- `"compact"`: summarizes the conversation's earlier turns via `astream_events_compact` (`/compact`, pattern 133).
- `"turn_continue"`: a crashed `"turn"` reclaimed mid-flight, continued with `astream_events_continue_turn`
  (see its docstring for why that is safe).

## Status

The producer writes "queued" with a turn or resume job; the worker that takes one publishes "started" before it runs anything (`_take_job`), again if
the job is reclaimed. A cancel has neither: it is answered by its outcome.

## A stop pressed while the job waited

`_take_job` also reads the stop flag. A stop sent after the job was queued is for it: a "turn" runs nothing, a "resume" runs nothing and ends the
pause, and a "turn_continue" is continued with the flag left up, so its first cancel check stops it and takes the half-done turn out of the thread.

## Ack and crash reclaim

A job publishes every event to the results stream, then acks, which is `streams.py::ack_and_delete`: `XACK` alone leaves the entry in the stream for
good (pattern 43). While a job runs its worker renews the conversation's lock (`_keep_lock_alive`), and `run()` reads from the queue only as many
entries as it has free slots, so a claimed entry's idle clock never runs while it waits to start (pattern 99). A worker that dies before the ack leaves the
request pending; `_reclaim_loop` (every worker runs one) sweeps those via `streams.py::reclaim_stale_entries`
(XAUTOCLAIM) and `_handle_reclaimed_job` decides per job whether re-running is provably safe:
- `"cancel"`, `"compact"`: always (idempotent).
- `"resume"`: always, because `app/core/tool_idempotency.py` guards every `mutating`/`outward` tool and a
  resume re-invokes the pending calls under the same `tool_call_id`s, so finished ones return their cached
  result. It answers only the pause it was first run against (`_answered_pause`), never a later one. If the dead
  worker's answer is already part of the turn (`_answer_was_taken`), it is republished as `"turn_continue"`:
  answering again found nothing waiting, after the approved call had run.
- `"turn"`/`"turn_continue"`: `_classify_reclaimed_turn` reads the checkpoint since the last `HumanMessage`:
  - `"dead_letter"`: the checkpoint can't be read; the turn already produced its final answer
    (`reclaimed_turn.turn_already_completed`; a retry would double-record its cost); or it crashed between a real
    `human_approval` interrupt and the ack.
  - `"retry_fresh"` (republished as `"turn"`): no `HumanMessage` yet, so the crash came before anything was
    checkpointed.
  - `"retry_continue"` (republished as `"turn_continue"`): checkpointed and unfinished. Safe even if a
    mutating tool already ran, because `astream_events_continue_turn` continues the checkpointed Pregel run,
    which never re-executes a task whose write is recorded (a fresh turn would mint new `tool_call_id`s).
- Everything but `dead_letter` is republished via `streams.py::republish_job` up to `MAX_AUTO_RECLAIM_RETRIES`.
  Beyond that, or on `dead_letter`, a `WORKER_LOST` error goes on the results stream and the job to a
  dead-letter stream (`streams.py::dead_letter_stream_key`).

## Who publishes

The HTTP API (`/chat/stream/queued`, `/chat/resume`, `/chat/cancel`) and nothing else: the CLI and the Telegram channel
are clients of those routes through the front door (specs/020). A `"turn"` carries `payload["unattended"]` when nobody can answer an approval
prompt (Telegram): the worker then drives `astream_events_turn_unattended` (auto-declines any pause, never
approves), and the flag survives a reclaim.
"""
import asyncio
import json
import logging
import signal
import socket
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import aclosing
from typing import Any, TypeAlias, cast

import redis.asyncio as redis

from app.adapters.inbound.workers.streams import (
    READ_BACKOFF_START_SECONDS,
    RECLAIM_ATTEMPTS_FIELD,
    ack_and_delete,
    acquire_thread_lock,
    claim_free_slots,
    claim_job,
    ensure_consumer_group,
    is_cancelled,
    is_missing_group,
    observe_queue_wait,
    pause_after_failed_read,
    publish_dead_letter,
    publish_result,
    reclaim_stale_entries,
    record_queue_depth,
    recover_missing_group,
    release_consumer,
    release_slots,
    release_thread_lock,
    remember_answered_pause,
    renew_thread_lock,
    republish_job,
    take_cancel_flag,
    trim_stale_entries,
)
from app.agent.runtime import approval_hints, hints, reclaimed_turn
from app.agent.runtime.compact import astream_events_compact
from app.agent.runtime.core import (
    AgentGraph,
    bind_domain,
    close_checkpointer_pool,
    init_graph_async,
)
from app.agent.runtime.stream import (
    astream_events_continue_turn,
    astream_events_continue_turn_unattended,
    astream_events_resume,
    astream_events_turn,
    astream_events_turn_unattended,
    cancel_run,
    get_pending_approval,
    stop_reason,
)
from app.bootstrap import close_adapters, verify_wired, wire
from app.core import log_context, metrics, spans
from app.core.config import (
    AGENT_WORKER_DOMAINS,
    AGENT_WORKER_MAX_CONCURRENCY,
    AGENT_WORKER_RECLAIM_IDLE_SECONDS,
    MAX_AUTO_RECLAIM_RETRIES,
    REQUESTS_STREAM_MAX_AGE_SECONDS,
    WORKER_RECLAIM_INTERVAL_SECONDS,
)
from app.core.errors import (
    ErrorCode,
    ErrorEnvelope,
    error_origin,
    internal_error_envelope,
)
from app.core.security import SecurityCtx
from app.platform import sql_store
from app.platform.logging_config import configure_logging
from app.platform.profiling import start_profiling
from app.platform.redis_client import UNAVAILABLE_ERRORS, StreamReadResponse, get_client
from app.platform.telemetry import configure_telemetry
from app.platform.worker_heartbeat import beat
from app.ports.outbound.domains import domain_catalog
from app.ports.outbound.jobs import (
    CONSUMER_GROUP,
    TERMINAL_EVENT_TYPES,
    THREAD_LOCK_TTL_SECONDS,
    requests_stream_key,
    status_event,
)

logger = logging.getLogger(__name__)

# Frees the thread lock; a handler calls it just before it publishes its terminal event (see `process_request`).
ReleaseLock: TypeAlias = Callable[[], Awaitable[None]]

_PROCESS_ID = uuid.uuid4().hex[:8]
CONSUMER_NAME = f"{socket.gethostname()}-{_PROCESS_ID}"
# What a client is told in the "started" status: the same random suffix, so it can be matched to this process's logs, without the host name.
WORKER_LABEL = f"w-{_PROCESS_ID}"
_MAX_CONCURRENCY = AGENT_WORKER_MAX_CONCURRENCY  # concurrent turns per worker
# process — bounds both the semaphore in run() and how many entries one
# xreadgroup call pulls, so this process never claims more than it's
# willing to start (unclaimed entries stay pending for the group).
_READ_COUNT = _MAX_CONCURRENCY
_BLOCK_MS = 5000
# A running job renews its conversation's lock this often: three beats per lifetime, so a lost beat or two (a Redis blip) still leaves it alive.
LOCK_RENEW_INTERVAL_SECONDS = THREAD_LOCK_TTL_SECONDS / 3


def parse_worker_domains(spec: str, known: list[str]) -> tuple[str, ...]:
    """`AGENT_WORKER_DOMAINS` as an ordered, duplicate-free tuple of registered names; `all` is every `known` one.
    Raises `ValueError` for a blank spec or an unknown name, so a typo stops the process instead of leaving a
    stream nobody reads."""
    names = [name.strip() for name in spec.split(",") if name.strip()]
    if not names:
        raise ValueError("AGENT_WORKER_DOMAINS is empty: name at least one domain, or `all`")
    if "all" in names:
        return tuple(known)
    unknown = [name for name in names if name not in known]
    if unknown:
        raise ValueError(f"Unknown AGENT_WORKER_DOMAINS {', '.join(map(repr, unknown))}: must be one of {', '.join(known)}, or `all`")
    return tuple(dict.fromkeys(names))


def _read_count_per_stream(domains: int, slots: int | None = None) -> int:
    """XREADGROUP's COUNT is per stream, so the budget (the free slots, by default all of them) is split across them (at least 1 each)."""
    return max(1, (_READ_COUNT if slots is None else slots) // domains)


async def _keep_lock_alive(client: redis.Redis, thread_id: str, token: str) -> None:
    """Renews the conversation's lock every `LOCK_RENEW_INTERVAL_SECONDS` until cancelled, so it need not outlast the longest turn: an unattended one
    runs several streams in a row and used to outlive a lock that was never extended (pattern 99). If it finds the lock is no longer ours it counts it,
    logs it and stops asking; it does not stop the turn, which may be nearly done."""
    while True:
        await asyncio.sleep(LOCK_RENEW_INTERVAL_SECONDS)
        try:
            still_ours = await renew_thread_lock(client, thread_id, token)
        except Exception as exc:  # noqa: BLE001 - a blip costs one beat; the lock has two more of slack, and the next beat asks again
            logger.warning("agent_worker_lock_renewal_failed", extra={"thread_id": thread_id, "error_class": type(exc).__name__})
            continue
        if not still_ours:
            metrics.agent_thread_lock_lost_total.inc()
            logger.warning("agent_worker_thread_lock_lost", extra={"thread_id": thread_id})
            return


def _log_ids(payload: dict[str, Any]) -> dict[str, str | None]:
    """The ids a job's log lines carry. Defensive: this runs before the `try` that acks, so a malformed payload must not raise here."""
    ctx = payload.get("ctx")
    ctx = ctx if isinstance(ctx, dict) else {}
    return {"thread_id": payload.get("thread_id"), "tenant": ctx.get("tenant"), "principal": ctx.get("principal")}


def _span_ids(ids: dict[str, str | None]) -> dict[str, str]:
    """The ids a trace is searched by. Never the principal: it may be an email."""
    return {f"agent.{name}": str(value) for name, value in ids.items() if value and name != "principal"}


async def _publish_events(
    client: redis.Redis,
    request_id: str,
    events: AsyncGenerator[dict[str, Any], None],
    release_lock: ReleaseLock,
    *,
    announce_to: tuple[SecurityCtx, str] | None = None,
) -> None:
    """Publishes a turn's events to its results stream, releasing the thread lock just before the terminal one.

    The stream is closed on EVERY exit, with `aclosing`: a bare `async for` does not close the
    generator when its loop is left by an exception (`publish_result` failing on a Redis blip, the
    task being cancelled while it awaits the publish), so the stream's own cleanup (finishing the
    trace, recording the turn as abandoned, releasing the budget hold) would run a loop turn
    AFTER this function's caller had already handled the failure. With it, that cleanup is done
    before the failure is seen, and does not depend on the event loop's finalizer hook.
    """
    async with aclosing(events) as stream:
        async for event in stream:
            if event.get("type") in TERMINAL_EVENT_TYPES:
                # Released BEFORE publishing, not after: publish_result itself
                # awaits a SECOND Redis round trip after its xadd (a TTL
                # refresh via `expire`) before returning — a reader polling via
                # `xread` can already see the xadd'd event and act on it (e.g.
                # POST /chat/resume fired the moment a client observes
                # approval_required) while that second round trip, and this
                # generator's own remaining cleanup, are still in flight.
                # Releasing first closes the window completely: by the time
                # ANY client could possibly observe this event, the lock is
                # already free. See process_request's `release_lock` docstring
                # for the real failure rate each ordering measured at.
                await release_lock()
            await publish_result(client, request_id, event)
            if announce_to is not None and event.get("type") == "approval_required":
                # After the event the person's own client is waiting for, so a hint never delays it. Only for a turn somebody can answer: an unattended one is declined
                # before it gets here (and is passed no `announce_to`), and a hint for it would name a pause that no longer exists.
                await approval_hints.announce(*announce_to)
            elif announce_to is not None and event.get("type") == "error":
                # A team run's turn that ended before it finished: nobody watches its stream, so the team channel is told (RUNTIME_PATTERNS.md 163).
                await approval_hints.announce_stopped(*announce_to, stop_reason(event))


async def _take_job(client: redis.Redis, request_id: str, payload: dict[str, Any]) -> bool:
    """The first thing a turn, resume or continue job does: deal with the stop flag, then tell the client a worker has it. In that order: a client may
    press stop the moment it is told, and a clear afterwards would erase that. True when the person already pressed stop while the job waited. If the
    publish fails the job fails with nothing run."""
    stopped = await take_cancel_flag(client, payload["thread_id"], payload.get("enqueued_at"))
    await publish_result(client, request_id, status_event("started", worker=WORKER_LABEL))
    # After that event, which is what `GET /chat/sessions/{id}/live` waits for: a page told first would ask, be answered "nothing yet" and wait for its safety poll.
    await hints.announce(payload.get("ctx"), payload["thread_id"], "started")
    return stopped


def _cancelled_event() -> dict[str, Any]:
    envelope = ErrorEnvelope(code=ErrorCode.CANCELLED, message="Cancelled by user.")
    return {"type": "error", "content": envelope.message, **envelope.to_dict()}


async def _end_stopped_job(client: redis.Redis, request_id: str, release_lock: ReleaseLock) -> None:
    """The terminal event of a job stopped before it ran, counted like any other cancelled turn."""
    metrics.agent_streaming_cancellation_total.inc()
    metrics.agent_requests_total.labels(outcome="cancelled").inc()
    await release_lock()  # before the terminal event: see _publish_events
    await publish_result(client, request_id, _cancelled_event())


async def _process_turn(client: redis.Redis, request_id: str, payload: dict[str, Any], release_lock: ReleaseLock) -> None:
    thread_id = payload["thread_id"]
    if await _take_job(client, request_id, payload):
        await _end_stopped_job(client, request_id, release_lock)  # nothing of the turn exists yet: not even the question is in the thread
        return

    async def cancel_check() -> bool:
        return await is_cancelled(client, thread_id)

    if payload.get("unattended"):
        # A caller with nobody to show an approval to (the Telegram channel): a pause is
        # declined here, so the channel only ever sees a finished turn and the conversation is
        # never left paused (constitution Principle II). No `cancel_check`: no HTTP caller can
        # name an unattended thread, so there is no /chat/cancel to poll for.
        events = astream_events_turn_unattended(
            payload["text"],
            thread_id,
            payload["ctx"],
            require_approval=payload.get("require_approval", False),
            read_only=payload.get("read_only", False),
            images=payload.get("images") or None,
        )
    else:
        events = astream_events_turn(
            payload["text"],
            thread_id,
            payload["ctx"],
            require_approval=payload.get("require_approval", False),
            read_only=payload.get("read_only", False),
            autonomous=payload.get("autonomous", False),  # attended turns only: the unattended path above has no way to ask for it
            images=payload.get("images") or None,
            cancel_check=cancel_check,
        )
    await _publish_events(client, request_id, events, release_lock, announce_to=None if payload.get("unattended") else (payload["ctx"], thread_id))


async def _process_turn_continue(client: redis.Redis, request_id: str, payload: dict[str, Any], release_lock: ReleaseLock) -> None:
    """Reclaim-only counterpart to `_process_turn`: same payload shape (the
    original `"turn"` job's, `kind` flipped by
    `_handle_reclaimed_job`/`_classify_reclaimed_turn`), but drives
    `astream_events_continue_turn` instead of `astream_events_turn` — see
    that function's own docstring for why continuing, not restarting, is
    what makes this retry safe. `text`/`images`/`require_approval` on the
    payload go unused here (the graph already has this turn's own
    `HumanMessage` checkpointed); kept on the payload rather than stripped,
    since `streams.py::republish_job` mutates only `kind`/the retry counter."""
    thread_id = payload["thread_id"]
    # A stop that came while the job waited leaves the flag up: the continued run's first cancel check ends it and tidies the half-done turn.
    await _take_job(client, request_id, payload)

    async def cancel_check() -> bool:
        return await is_cancelled(client, thread_id)

    if payload.get("unattended"):
        # The retry of an unattended turn is unattended too: `republish_job` keeps the flag,
        # and a continuation that reached an approval gate would otherwise end the job at an
        # `approval_required` its channel cannot answer.
        events = astream_events_continue_turn_unattended(thread_id, payload["ctx"])
    else:
        events = astream_events_continue_turn(thread_id, payload["ctx"], cancel_check=cancel_check)
    await _publish_events(client, request_id, _discard_what_was_sent(events), release_lock, announce_to=None if payload.get("unattended") else (payload["ctx"], thread_id))


async def _discard_what_was_sent(events: AsyncGenerator[dict[str, Any], None]) -> AsyncGenerator[dict[str, Any], None]:
    """`retry` ahead of a continued turn's first event. The worker that died may have sent part of an answer and the continued run writes it again:
    a reader appended the whole answer to the half it had (pattern 124). Whether or not anything was sent: the results stream may have expired before
    the job was reclaimed. Ahead of the first event, not of the run, so that a publish failing here still closes the run's stream."""
    async with aclosing(events) as stream:
        first = True
        async for event in stream:
            if first:
                first = False
                yield {"type": "retry"}
            yield event


async def _process_resume(client: redis.Redis, request_id: str, payload: dict[str, Any], release_lock: ReleaseLock) -> None:
    thread_id = payload["thread_id"]
    # A flag left from the streaming phase that led to this pause (a /chat/cancel that raced the turn pausing on its own) is older than this job,
    # so it is removed: the approval the person gave since is the later word. A stop sent after the approval was queued wins over it.
    if await _take_job(client, request_id, payload):
        await cancel_run(thread_id, payload["ctx"])  # the approved call never runs, and the conversation is not left paused
        await _end_stopped_job(client, request_id, release_lock)
        return

    async def cancel_check() -> bool:
        return await is_cancelled(client, thread_id)

    approval_id = await _answered_pause(client, request_id, payload)
    await _publish_events(
        client,
        request_id,
        astream_events_resume(thread_id, approved=payload["approved"], ctx=payload["ctx"], approval_id=approval_id, cancel_check=cancel_check),
        release_lock,
        announce_to=(payload["ctx"], thread_id),
    )


async def _answered_pause(client: redis.Redis, request_id: str, payload: dict[str, Any]) -> str | None:
    """The pause this resume job answers: the one the client named, else the one waiting when a worker first took the job, remembered under the job's id.

    A reclaimed resume is run again. If the first run had reached a LATER pause before it died, resuming blindly approved a write nobody had been shown
    (constitution Principle II); remembered, the later pause has another id and the job is refused as superseded."""
    if payload.get("approval_id"):
        return str(payload["approval_id"])
    pending = await get_pending_approval(payload["thread_id"])
    found = (pending or {}).get("approval_id")
    return await remember_answered_pause(client, request_id, found)


async def _process_compact(client: redis.Redis, request_id: str, payload: dict[str, Any], release_lock: ReleaseLock) -> None:
    """`/compact`: summarize the conversation's earlier turns (`runtime/compact.py`)."""
    thread_id = payload["thread_id"]
    if await _take_job(client, request_id, payload):
        await _end_stopped_job(client, request_id, release_lock)
        return

    async def cancel_check() -> bool:
        return await is_cancelled(client, thread_id)

    await _publish_events(client, request_id, astream_events_compact(thread_id, payload["ctx"], cancel_check=cancel_check), release_lock)


async def _process_cancel(client: redis.Redis, request_id: str, payload: dict[str, Any], release_lock: ReleaseLock) -> None:
    """Cancels a PAUSED turn only — an actively-streaming one is a no-op
    here (`cancel_run` reports "nothing to cancel", same as a thread never
    paused at all; see module docstring)."""
    cancelled = await cancel_run(payload["thread_id"], payload["ctx"])
    event = _cancelled_event() if cancelled else {"type": "done"}
    await release_lock()  # single-shot job, always terminal — see _publish_events's comment
    await publish_result(client, request_id, event)


_DISPATCH = {
    "turn": _process_turn,
    "turn_continue": _process_turn_continue,
    "resume": _process_resume,
    "cancel": _process_cancel,
    "compact": _process_compact,
}


async def process_request(client: redis.Redis, entry_id: str, fields: dict[str, Any], *, domain: str) -> None:
    """Dispatch one job by `payload["kind"]` and stream its events back, on `domain`'s graph. Always ack (on
    `domain`'s stream), even on failure: a redelivered, already-attempted request would re-run the same
    side-effecting tool calls.

    Every job kind first acquires `streams.py::acquire_thread_lock` for its `thread_id`. The module docstring
    notes a turn holds no IN-PROCESS state a sibling could corrupt, which is true of this process's memory but
    not of the shared Postgres checkpointer: two jobs on the SAME thread_id (a double-submit, a retry, or a
    resume racing a fresh turn, possibly on different worker replicas) both write through it, and nothing
    upstream rules that out. A busy thread fails FAST with `ErrorCode.THREAD_BUSY` rather than queueing behind
    the in-flight job, which would let a double-submit produce two real turns.

    The handler calls `release_lock` (passed in below) BEFORE publishing a terminal event. Both weaker
    orderings were measured against a real 40-way concurrent HITL pause/resume load
    (tests/integration/test_worker_scaling.py):
    - releasing in this function's own `finally` (after the handler fully returns) spuriously rejected ~1/3 of
      resumes as THREAD_BUSY;
    - releasing right after publishing the terminal event, still awaiting `publish_result` first, cut that to
      ~1/8 but didn't close it: `publish_result` awaits a SECOND Redis round trip (a TTL refresh) after its
      `xadd`, and an `xread` reader can see the xadd'd event during it.

    Only releasing BEFORE `publish_result` closes the window: by the time any client can observe the terminal
    event, the lock is already free.
    """
    payload = json.loads(fields["payload"])
    request_id = payload["request_id"]
    kind = payload.get("kind", "turn")
    observe_queue_wait("agent", payload)  # how long this job waited for a worker (R17)
    handler = _DISPATCH.get(kind)
    lock_token = uuid.uuid4().hex
    lock_released = False
    renewal: asyncio.Task[None] | None = None  # started once the lock is ours; see `_keep_lock_alive`

    async def release_lock() -> None:
        """Idempotent — safe to call from the handler (the normal path,
        right after a terminal event) AND from this function's own
        `finally` below (the safety net for a handler that raises before
        ever reaching a terminal event, or a legacy/future handler that
        forgets to call it itself). The `nonlocal` guard avoids a wasted
        second Redis round trip on the common path; `release_thread_lock`
        itself is also safe to call twice regardless (compare-and-delete
        against `lock_token`), so this is belt-and-suspenders, not load-bearing."""
        nonlocal lock_released
        if lock_released:
            return
        lock_released = True
        # Stopped first: a lock about to be released is not renewed, and a renewal that found it gone would report it lost.
        if renewal is not None:
            renewal.cancel()
        await release_thread_lock(client, thread_id, lock_token)

    ids = _log_ids(payload)
    traced = spans.job_span(
        f"agent_job {kind}",
        payload,
        retried=bool(payload.get(RECLAIM_ATTEMPTS_FIELD)),
        attributes={"agent.job.kind": str(kind), "agent.domain": domain, "agent.request_id": str(request_id), **_span_ids(ids)},
    )
    with traced as job, log_context.scope(request_id=request_id, domain=domain, **ids), bind_domain(domain):
        started = time.monotonic()
        logger.info("agent_job_started", extra={"kind": kind})
        ran = False  # a job that was withdrawn or found its conversation busy ran nothing, so it has nothing to say ended
        try:
            thread_id = payload["thread_id"]
            if handler is None:
                raise ValueError(f"unknown job kind: {kind!r}")
            if not await claim_job(client, request_id):
                logger.info("agent_job_withdrawn", extra={"kind": kind})  # its client has its answer already; acked below, never run
                return
            if not await acquire_thread_lock(client, thread_id, lock_token):
                envelope = ErrorEnvelope(
                    code=ErrorCode.THREAD_BUSY,
                    message="Another turn is already in progress on this conversation. Please wait for it to finish.",
                )
                await publish_result(
                    client,
                    request_id,
                    {"type": "error", "content": envelope.message, **envelope.to_dict()},
                )
                return
            renewal = asyncio.create_task(_keep_lock_alive(client, thread_id, lock_token))
            try:
                ran = True
                await handler(client, request_id, payload, release_lock)
            finally:
                await release_lock()
        except Exception as exc:  # noqa: BLE001 - the queue must keep moving regardless
            spans.failed(job, exc)
            logger.warning(
                "agent_worker_turn_failed",
                extra={
                    "request_id": request_id,
                    "domain": domain,
                    "kind": kind,
                    "error_class": type(exc).__name__,
                    "origin": error_origin(exc),  # where, not what: see errors.error_origin
                },
            )
            # Not `str(exc)`: the caller gets the generic envelope, never the exception's own
            # text (an internal hostname, a SQL fragment, a DSN — pattern 30). The worker's own
            # diagnostics, like the unknown-kind ValueError above, are for the operator's logs.
            envelope = internal_error_envelope(exc)
            await publish_result(
                client, request_id, {"type": "error", "content": envelope.message, **envelope.to_dict()}
            )
        finally:
            if ran:
                # After the terminal event (the error one too: it is published above) and the lock's release, so a page that hears it finds the conversation as it will stay.
                await hints.announce(payload.get("ctx"), str(payload.get("thread_id") or ""), "settled")
            await ack_and_delete(client, requests_stream_key(domain), CONSUMER_GROUP, entry_id)
            logger.info("agent_job_finished", extra={"kind": kind, "duration_ms": int((time.monotonic() - started) * 1000)})


async def _process_with_limit(
    client: redis.Redis, entry_id: str, fields: dict[str, Any], semaphore: asyncio.Semaphore, *, domain: str
) -> None:
    """Runs one job under `semaphore` and releases it when done, success or
    failure — `process_request` already acks regardless of outcome, so this
    wrapper only owns the concurrency slot."""
    try:
        await process_request(client, entry_id, fields, domain=domain)
    finally:
        semaphore.release()


async def _classify_reclaimed_turn(graph: AgentGraph, thread_id: str) -> str:
    """Returns `"dead_letter"`, `"retry_fresh"` or `"retry_continue"` for a reclaimed `"turn"`/`"turn_continue"`
    job, from the thread's checkpointed state. Read-only (`graph.aget_state`, as `get_session_messages` and
    `resumability_error_async` use); it never re-runs anything.

    It finds the last message the PERSON sent (`reclaimed_turn.last_turn_messages`, not the retry feedback `retry_output` writes
    as a tagged `HumanMessage`). Every turn appends one fresh `HumanMessage` before anything else, so
    everything after it belongs to the most recent turn: the crashed one, or, if the crash came before that
    message was checkpointed, a DIFFERENT, completed one.

    - `"retry_fresh"`: no `HumanMessage` anywhere, so the thread never reached its first turn. Republished as
      an ordinary `"turn"` with the original text.
    - `"dead_letter"`: the checkpoint can't be read; or the messages after the last `HumanMessage` show the
      turn already produced its final answer (`reclaimed_turn.turn_already_completed`); or the checkpoint is paused at a
      real `human_approval` interrupt (`state.tasks[i].interrupts`, not `state.next`, see
      `graph/hitl.py::_resumability_error_from_state`). A healthy worker acks a job that reaches a pause like
      one that finishes, so a reclaimed turn finding one means the crash landed just AFTER the interrupt
      fired, which belongs to `astream_events_resume`'s `Command(resume=...)`, not a bare continuation.
    - `"retry_continue"`: anything else; the turn's `HumanMessage` is checkpointed and unfinished. Republished
      as `"turn_continue"` (`astream_events_continue_turn`). Safe EVEN IF a mutating/outward tool already
      completed, with no per-tool check: continuing the checkpointed run, rather than restarting with
      `astream_events_turn` (which mints `tool_call_id`s `tool_idempotency.py` has never seen), makes it
      structurally safe, not heuristic.

    Deliberately conservative in one edge: if the crash came before this turn's own `HumanMessage` was
    checkpointed, the last one found belongs to the PRECEDING turn, normally `turn_already_completed`, so
    this reports `"dead_letter"` for a turn that never started. That is a false negative (dead-lettering
    something safe to retry), never a false positive, which is cheaper than tracking where a turn's messages
    start.
    """
    try:
        state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    except Exception as exc:  # noqa: BLE001 - can't prove safety, so treat it as unsafe
        logger.warning(
            "agent_worker_reclaim_checkpoint_unreadable",
            extra={"thread_id": thread_id, "error_class": type(exc).__name__},
        )
        return "dead_letter"

    messages = (state.values or {}).get("messages", []) if state else []
    turn_messages = reclaimed_turn.last_turn_messages(messages)
    if turn_messages is None:
        return "retry_fresh"  # this thread never even reached its first turn
    if reclaimed_turn.turn_already_completed(turn_messages):
        return "dead_letter"
    if state.next and any(task.interrupts for task in state.tasks):
        return "dead_letter"  # crashed strictly after reaching a real pause
    if not state.next:
        # Unfinished (no final answer, checked above), yet nothing is pending to run. A turn
        # that stopped mid-flight always has a next node, so this is a checkpoint whose pending
        # node this build no longer recognises: LangGraph names the channel that triggers a node
        # after the edge feeding it, so a renamed router (or a removed node) hides the pending
        # one and a resume silently runs nothing (verified: tests/agent/graph/test_checkpoint_across_a_topology_change.py).
        # "Continuing" it would end the turn with no answer, so it is dead-lettered instead and
        # the caller is told to retry.
        metrics.agent_checkpoint_issue_total.labels(reason="nothing_to_continue").inc()
        logger.warning("agent_worker_reclaim_nothing_to_continue", extra={"thread_id": thread_id})
        return "dead_letter"
    return "retry_continue"


async def _answer_was_taken(graph: AgentGraph, thread_id: str, approval_id: str | None) -> bool:
    """Whether a reclaimed resume's decision is already in the turn: the pause it answered is no longer the one waiting, and the current turn is the one
    that asked it. Answering again then found nothing waiting (`checkpoint_lost`) although the approved call had run, and left the turn unfinished,
    or, at a LATER pause, said nothing had been decided (pattern 119). Continued instead, the turn ends, or shows the pause it reached.

    False whenever that cannot be shown (no id, an unreadable checkpoint, another turn since): the resume is then run again, as before."""
    if approval_id is None:
        return False
    try:
        state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    except Exception as exc:  # noqa: BLE001 - the resume job reads it again and says what it finds
        logger.warning("agent_worker_reclaim_checkpoint_unreadable", extra={"thread_id": thread_id, "error_class": type(exc).__name__})
        return False
    waiting = next((intr.value for task in state.tasks for intr in task.interrupts), None) if state.next else None
    if waiting is not None and waiting.get("approval_id") == approval_id:
        return False  # not decided yet
    turn = reclaimed_turn.last_turn_messages((state.values or {}).get("messages", []))
    return turn is not None and reclaimed_turn.asked_for(turn, approval_id)


async def _handle_reclaimed_job(client: redis.Redis, entry_id: str, fields: dict[str, Any], *, graph: AgentGraph, domain: str) -> None:
    """One entry `_reclaim_loop` found idle past
    `AGENT_WORKER_RECLAIM_IDLE_SECONDS` — its original consumer almost
    certainly died before ever reaching `process_request`'s own ack (a live
    worker acks well within that margin; see the config field's own
    docstring for the sizing). See this module's own docstring for the
    per-kind retry-safety policy this function and `_classify_reclaimed_turn`
    implement together; either path finishes by acking this entry so it's
    never reclaimed again."""
    try:
        payload = json.loads(fields["payload"])
    except (KeyError, json.JSONDecodeError) as exc:
        logger.warning(
            "agent_worker_reclaimed_payload_unreadable",
            extra={"entry_id": entry_id, "error_class": type(exc).__name__},
        )
        await _dead_letter_reclaimed(client, entry_id, {}, reason="unreadable_payload", domain=domain)
        return

    request_id = payload.get("request_id")
    thread_id = payload.get("thread_id")
    kind = payload.get("kind", "turn")
    attempts = payload.get(RECLAIM_ATTEMPTS_FIELD, 0)
    logger.warning(
        "agent_worker_job_reclaimed",
        extra={
            "entry_id": entry_id,
            "request_id": request_id,
            "domain": domain,
            "thread_id": thread_id,
            "kind": kind,
            "attempts": attempts,
        },
    )

    if kind in ("cancel", "compact"):
        safe_to_retry = True  # a compaction that had already landed leaves one turn, so a second run finds nothing to summarize
    elif kind == "resume":
        safe_to_retry = True
        answered = payload.get("approval_id") or (await remember_answered_pause(client, request_id, None) if request_id else None)
        if thread_id is not None and await _answer_was_taken(graph, thread_id, answered):
            payload["kind"] = "turn_continue"  # the decision is part of the turn already: finish the turn, do not answer again
    elif kind in ("turn", "turn_continue") and thread_id is not None:
        action = await _classify_reclaimed_turn(graph, thread_id)
        safe_to_retry = action != "dead_letter"
        if safe_to_retry:
            # Stamp the DECISION onto the kind that gets republished, not
            # just whether to retry at all — a plain "turn" retry (a fresh
            # astream_events_turn call) is what used to make retrying a
            # turn that already ran a mutating/outward tool unsafe; see
            # _classify_reclaimed_turn's own docstring.
            payload["kind"] = "turn" if action == "retry_fresh" else "turn_continue"
    else:
        safe_to_retry = False

    if safe_to_retry and attempts < MAX_AUTO_RECLAIM_RETRIES:
        await republish_job(client, requests_stream=requests_stream_key(domain), payload=payload)
        metrics.agent_worker_job_reclaimed_total.labels(queue="agent", outcome="retried").inc()
        await ack_and_delete(client, requests_stream_key(domain), CONSUMER_GROUP, entry_id)  # after the republish, never before
        return

    # Not safe (a "turn"/"turn_continue" that already finished or is
    # paused at a real interrupt), or safe but out of retries — surface +
    # archive, same as this always did before retry support existed.
    if request_id:
        envelope = ErrorEnvelope(
            code=ErrorCode.WORKER_LOST,
            message="The worker handling this request stopped responding before it finished. Please try again.",
        )
        await publish_result(
            client, request_id, {"type": "error", "content": envelope.message, **envelope.to_dict()}
        )
    # Deliberately NOT releasing thread_id's lock here: no token to
    # compare-and-delete against (the dead worker held it, not us). The dead
    # worker stopped renewing it, and Settings refuses an
    # AGENT_WORKER_RECLAIM_IDLE_SECONDS that does not exceed
    # THREAD_LOCK_TTL_SECONDS, so by the time a job is reclaimed its lock has
    # already self-expired (pattern 99).
    await _dead_letter_reclaimed(client, entry_id, payload, reason="worker_lost", domain=domain)


async def _dead_letter_reclaimed(client: redis.Redis, entry_id: str, payload: dict[str, Any], *, reason: str, domain: str) -> None:
    stream = requests_stream_key(domain)
    metrics.agent_worker_job_reclaimed_total.labels(queue="agent", outcome="dead_lettered").inc()
    await publish_dead_letter(client, requests_stream=stream, entry_id=entry_id, payload=payload, reason=reason)
    await ack_and_delete(client, stream, CONSUMER_GROUP, entry_id)


async def _reclaim_loop(client: redis.Redis, stop_event: asyncio.Event, *, graphs: dict[str, AgentGraph]) -> None:
    """Runs for this whole process's life, alongside `run()`'s own read
    loop: every `WORKER_RECLAIM_INTERVAL_SECONDS`, sweeps each served
    domain's requests stream (`graphs` is domain name -> its graph) for
    entries abandoned by a worker that died mid-job
    (any replica's reclaim loop can claim any OTHER replica's abandoned
    entry — `XAUTOCLAIM` operates on the whole consumer group, not just
    this process's own pending list). A transient Redis error is logged and
    retried next interval rather than raised — the one thing worse than a
    slow reclaim pass is no reclaim pass ever again for this process."""
    min_idle_ms = AGENT_WORKER_RECLAIM_IDLE_SECONDS * 1000
    while not stop_event.is_set():
        beat("agent", "reclaim")  # proof of life for the container's health check (app/platform/worker_heartbeat.py)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=WORKER_RECLAIM_INTERVAL_SECONDS)
            return  # stop_event was set during the wait — shutting down
        except TimeoutError:
            pass  # normal case: interval elapsed, run a pass below
        for domain, graph in graphs.items():
            try:
                entries = await reclaim_stale_entries(
                    client,
                    stream=requests_stream_key(domain),
                    group=CONSUMER_GROUP,
                    consumer=CONSUMER_NAME,
                    min_idle_ms=min_idle_ms,
                )
                for entry_id, fields in entries:
                    await _handle_reclaimed_job(client, entry_id, fields, graph=graph, domain=domain)
                await trim_stale_entries(client, requests_stream_key(domain), max_age_seconds=REQUESTS_STREAM_MAX_AGE_SECONDS)
                await record_queue_depth(client, requests_stream_key(domain), CONSUMER_GROUP, domain)  # the gauges the backlog alert reads (R17)
            except Exception as exc:  # noqa: BLE001 - one bad pass must not end reclaim for this process's whole life, nor for the other domains
                logger.warning("agent_worker_reclaim_pass_failed", extra={"domain": domain, "error_class": type(exc).__name__})


def _make_groups(client: redis.Redis, domains: Sequence[str]) -> Callable[[], Awaitable[None]]:
    async def make() -> None:
        for name in domains:
            await ensure_consumer_group(client, name)

    return make


async def run() -> None:
    wire()
    verify_wired()
    domains = parse_worker_domains(AGENT_WORKER_DOMAINS, domain_catalog.get().names())  # fails loud on a typo
    # One graph per served domain, built now so a bad manifest stops the process at boot. The first call opens the
    # durable checkpointer on THIS process's own loop; every domain shares it. Kept for _reclaim_loop, which reads
    # a reclaimed job's checkpointed state (read-only) through its own domain's graph.
    graphs = {name: await init_graph_async(name) for name in domains}
    streams = {requests_stream_key(name): name for name in domains}  # stream -> domain
    client = get_client()
    for name in domains:
        await ensure_consumer_group(client, name)
    logger.info(
        "agent_worker_started",
        extra={"consumer": CONSUMER_NAME, "domains": list(domains), "max_concurrency": _MAX_CONCURRENCY},
    )

    # Graceful shutdown: SIGTERM/SIGINT sets this instead of killing the
    # loop mid-read. Checked only BETWEEN xreadgroup calls, never inside
    # the entries loop, so every already-claimed job runs to completion and
    # gets acked before exit. A worker that dies WITHOUT this graceful path
    # (killed, crashed) still leaves an abandoned entry behind, same as
    # ever — that's what _reclaim_loop below, run by every replica in the
    # pool, recovers from.
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)

    reclaim_task = asyncio.create_task(_reclaim_loop(client, stop_event, graphs=graphs))

    # Bounds jobs this process runs at once. The slots are taken BEFORE the read, and the read asks for no more entries than it holds, so a worker that
    # is full reads nothing: entries stay pending for the group instead of being claimed and left to wait, which made their idle clock measure the queue
    # and got healthy jobs reclaimed (pattern 99). COUNT is per stream, so with several streams a read can return more than the slots held: each entry
    # beyond them waits for a slot as it used to.
    semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)
    in_flight: set[asyncio.Task[Any]] = set()

    read_backoff = READ_BACKOFF_START_SECONDS
    while not stop_event.is_set():
        beat("agent", "read")
        free = await claim_free_slots(
            semaphore, stop_event, limit=_MAX_CONCURRENCY, wait_seconds=_BLOCK_MS / 1000, on_wait=lambda: beat("agent", "read")
        )
        if not free:
            continue  # told to stop while every slot was busy
        try:
            response = cast(
                StreamReadResponse,
                await client.xreadgroup(
                    CONSUMER_GROUP,
                    CONSUMER_NAME,
                    dict.fromkeys(streams, ">"),
                    count=_read_count_per_stream(len(domains), free),
                    block=_BLOCK_MS,
                ),
            )
        except UNAVAILABLE_ERRORS as exc:
            # A Redis restart or a dropped connection used to end the process and, with it, every turn running in it (pattern 43). Reading is safe to
            # repeat: an entry delivered but lost on the wire stays pending and is reclaimed. Only a read: the client is NOT set to retry every command.
            release_slots(semaphore, free)
            metrics.agent_worker_queue_read_failed_total.labels(queue="agent").inc()
            logger.warning("agent_worker_queue_read_failed", extra={"queue": "agent", "error_class": type(exc).__name__})
            read_backoff = await pause_after_failed_read(stop_event, read_backoff)
            continue
        except redis.ResponseError as exc:
            if not is_missing_group(exc):
                raise  # a WRONGTYPE or a NOAUTH is not cured by waiting
            release_slots(semaphore, free)
            read_backoff = await recover_missing_group(_make_groups(client, domains), queue="agent", stop_event=stop_event, delay=read_backoff)
            continue
        read_backoff = READ_BACKOFF_START_SECONDS
        held = free
        for stream, entries in response or []:
            for entry_id, fields in entries:
                if held:
                    held -= 1
                else:
                    await semaphore.acquire()
                task = asyncio.create_task(
                    _process_with_limit(client, entry_id, fields, semaphore, domain=streams[stream])
                )
                in_flight.add(task)
                task.add_done_callback(in_flight.discard)
        release_slots(semaphore, held)  # what the read did not use

    logger.info(
        "agent_worker_stopping", extra={"consumer": CONSUMER_NAME, "in_flight": len(in_flight)}
    )
    # Let every already-claimed job finish (and ack) instead of abandoning
    # it mid-turn — see the graceful-shutdown comment above.
    if in_flight:
        await asyncio.gather(*in_flight)
    await reclaim_task  # stop_event already set above, so this returns promptly
    # Each start made a new consumer name; without this the group's list grows by one per restart. After the jobs above finished, so it owns nothing pending.
    for stream in streams:
        await release_consumer(client, stream, CONSUMER_GROUP, CONSUMER_NAME)
    await client.aclose()
    # Same reasoning as app/adapters/inbound/api/main.py's lifespan shutdown: the MCP bridge a sandbox tool started is a child process of this one.
    await close_adapters()
    # Same reasoning as app/adapters/inbound/api/main.py's lifespan shutdown: a turn may have
    # opened platform/sql_store.py's connection pool; leaving it open past exit
    # produces the "couldn't stop thread... within 5.0 seconds" warning
    # documented there. No-op if this worker never touched it.
    await sql_store.close_pool()
    # Same reasoning for the checkpointer's pool — init_graph_async() above
    # always opens it, so this is never a no-op here.
    await close_checkpointer_pool()


if __name__ == "__main__":
    configure_logging(service="agent-core-agent-worker")
    configure_telemetry("agent-core-agent-worker")
    # One tag value: a comma would read as a separator in a Pyroscope query.
    start_profiling("agent-core-agent-worker", domain="+".join(d.strip() for d in AGENT_WORKER_DOMAINS.split(",") if d.strip()))
    asyncio.run(run())
