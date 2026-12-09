"""`GET /chat/events`: one stream per open page that says when a turn started or ended in a conversation the person may read (specs/035, docs/RUNTIME_PATTERNS.md 168).

It replaces a page asking `GET /chat/sessions/{id}/live` on a timer. A frame is a SIGNAL (a kind and two ids), never state: the page asks the API what it wants to know,
as itself, through the routes that check access, so what this stream says can be wrong or late but can show nothing. Who hears what is decided once, from both ends
(`app/core/hint_audience.py`): the stream listens on the person's own channel and on the channel of each domain where their verified roles make them a reader or an approver.

What bounds it, each for a reason found by thinking about a deploy, a revoked person or a stuck tab:
- `HINTS_MAX_AGE_SECONDS`: the stream ends with `bye` and the page reconnects. That is when roles are read again (the front door verified them once, at connect), and what spreads
  reconnects after a deploy instead of tying them to one instant.
- `HINTS_MAX_PER_PERSON` open streams per person in one process (a 429 past it). The front door's read limit bounds how often a person may CONNECT; this bounds how many
  they may hold. It is per API process, so a deployment with N replicas lets one person hold up to N times as many.
- A stop signal ends every stream at once with `bye` (`drain.py`), or a deploy would wait for pages that never leave.
- A reader that falls behind is sent one `resync` in place of its backlog (the bus), so a stalled tab holds a bounded queue, never an unbounded one.
"""
import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from starlette.types import Receive, Scope, Send

from app.adapters.inbound.api import drain as drain_module
from app.adapters.inbound.api.deps import get_ctx
from app.adapters.inbound.api.events import EventStreamResponse, HintStreamEvent
from app.agent.runtime import sessions
from app.core import hint_audience, metrics
from app.core.config import (
    HINTS_ENABLED,
    HINTS_KEEPALIVE_SECONDS,
    HINTS_MAX_AGE_SECONDS,
    HINTS_MAX_PER_PERSON,
)
from app.core.security import SecurityCtx, roles_of
from app.ports.outbound.hints import hint_bus

router = APIRouter()
logger = logging.getLogger(__name__)

_open: dict[tuple[str, str], int] = {}  # open streams per (tenant, person) in this process


@dataclass
class _Seat:
    """One open stream's place in the per-person count and in the opened/closed metrics. Taken in the route, with no await between the check and the take, so a burst of
    connects cannot all pass the check; given back by the response's own `__call__`, so a disconnect at any point returns it."""

    key: tuple[str, str]
    reason: str = "client"
    held: bool = True

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        remaining = _open.get(self.key, 1) - 1
        if remaining > 0:
            _open[self.key] = remaining
        else:
            _open.pop(self.key, None)
        metrics.agent_hint_streams_closed_total.labels(reason=self.reason).inc()


class _SeatedStream(EventStreamResponse):
    def __init__(self, content: AsyncIterator[str], seat: _Seat, **kwargs: Any) -> None:
        super().__init__(content, **kwargs)
        self._seat = seat

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._seat.release()


def _frame(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event)}\n\n"


async def _frames(channels: list[str], seat: _Seat, draining: drain_module.Drain) -> AsyncIterator[str]:
    """The stream: `hello` once it listens, a `hint` per signal, an SSE comment while it is silent, `bye` when it ends by the server's choice."""
    loop = asyncio.get_running_loop()
    stop = asyncio.ensure_future(draining.wait())
    pending: asyncio.Future[Any] | None = None
    try:
        try:
            async with hint_bus.get().subscribe(channels) as subscription:
                yield _frame({"type": "hello", "max_age_seconds": HINTS_MAX_AGE_SECONDS, "keepalive_seconds": HINTS_KEEPALIVE_SECONDS})
                deadline = loop.time() + HINTS_MAX_AGE_SECONDS
                while True:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        seat.reason = "age"
                        yield _frame({"type": "bye", "reason": "age"})
                        return
                    pending = asyncio.ensure_future(subscription.next(min(float(HINTS_KEEPALIVE_SECONDS), remaining)))
                    await asyncio.wait({pending, stop}, return_when=asyncio.FIRST_COMPLETED)
                    if stop.done():
                        seat.reason = "drain"
                        yield _frame({"type": "bye", "reason": "drain"})
                        return
                    hint = pending.result()
                    pending = None
                    if hint is None:
                        yield ": keepalive\n\n"  # nothing for this long: a proxy or load balancer must not take the stream for dead
                    else:
                        yield _frame({"type": "hint", "kind": hint.kind, "thread_id": hint.thread_id, "domain": hint.domain})
        except (asyncio.CancelledError, GeneratorExit):
            raise  # the page went away: the seat's reason stays "client"
        except Exception as exc:  # noqa: BLE001 - the broker is unreachable or broke: say so and let the page poll, never a 500 inside an open stream
            seat.reason = "error"
            logger.warning("hint_stream_failed", extra={"error_class": type(exc).__name__})
            yield _frame({"type": "bye", "reason": "unavailable"})
    finally:
        stop.cancel()
        if pending is not None:
            pending.cancel()


@router.get(
    "/chat/events",
    tags=["sessions"],
    response_class=EventStreamResponse,
    responses={
        200: {
            "description": "A server-sent event stream of `data: <event>` frames, with `: keepalive` comments while it is silent: `hello` once it is listening, a `hint` for each "
            "turn that started or ended in a conversation the caller may read, and `bye` when the server ends it (`age`, `drain`, or `unavailable`). Reconnect after `bye` or a "
            "dropped connection, with a wait that has jitter, and refetch what is shown on every `hello`. The schema is that of one event.",
            "model": HintStreamEvent,
        },
        404: {"description": "Turn hints are not enabled on this deployment: poll `GET /chat/sessions/{thread_id}/live` instead."},
        429: {"description": "The caller already holds as many of these streams as the server allows. `Retry-After` says when to try again."},
        503: {"description": "The server is stopping. Reconnect after the `Retry-After` wait."},
    },
)
async def chat_events(ctx: SecurityCtx = Depends(get_ctx)) -> EventStreamResponse:
    """Tells the page when a turn started or ended in a conversation the caller may read, so it need not ask. A signal, never state: ids and a kind only, and the page asks the
    API, as itself, for anything else. At most once, and best effort: keep a slow poll for what a lost hint would have shown."""
    if not HINTS_ENABLED:
        metrics.agent_hint_stream_refused_total.labels(reason="disabled").inc()
        raise HTTPException(status_code=404, detail="not found")
    if drain_module.drain.draining:
        raise HTTPException(status_code=503, detail="stopping", headers={"Retry-After": "5"})
    key = (ctx["tenant"], ctx["principal"])
    if _open.get(key, 0) >= HINTS_MAX_PER_PERSON:
        metrics.agent_hint_stream_refused_total.labels(reason="too_many").inc()
        raise HTTPException(status_code=429, detail="too many open event streams", headers={"Retry-After": "30"})
    rules = sessions.access_rules()
    channels = hint_audience.listen_channels(
        rules, tenant=ctx["tenant"], principal=ctx["principal"], roles=roles_of(ctx), candidate_domains=hint_audience.candidate_domains(rules)
    )
    _open[key] = _open.get(key, 0) + 1
    metrics.agent_hint_streams_opened_total.inc()
    seat = _Seat(key)
    return _SeatedStream(
        _frames(channels, seat, drain_module.drain), seat, headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    )
