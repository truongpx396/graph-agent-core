"""An answer's trail: the steps a person watched it take, how long it worked and what its model calls used. Kept when the turn ends, so a reopened
conversation shows the same "Worked for" line and usage footer the live page did (docs/CHANNEL_PATTERNS.md 167).

Built from the events the run streams (`stream.py::_run_turn` feeds it each one), not from the checkpoint: a specialist's own steps and a call's duration
exist only in the events. A turn that pauses for approval keeps what it did so far as the conversation's open trail; the resume adds to it and files the whole
under the answer. A new turn never adds to an open trail: one left there belongs to a pause that was cancelled.
"""
import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any

from app.core import metrics
from app.core.security import SecurityCtx
from app.ports.outbound.trails import answer_trails

logger = logging.getLogger(__name__)

# What a step keeps of its two events. Not `args`: what a call was about is its `subject`, already scrubbed and cut short by the server.
_START_KEYS = ("call_id", "tool", "label", "subject", "tier", "subagent", "parent_call_id")
# The trail is written before the turn's last event is yielded: a slow store must not hold the person's answer.
KEEP_TIMEOUT_SECONDS = 2.0


class TurnTrail:
    """What one run of a turn showed, from the events it yields."""

    def __init__(self) -> None:
        self._started = time.monotonic()
        self.steps: list[dict[str, Any]] = []
        self.usage: dict[str, Any] | None = None

    def see(self, event: Mapping[str, Any]) -> None:
        kind = event.get("type")
        if kind == "tool_start":
            step = {key: event.get(key) for key in _START_KEYS}
            self.steps.append({**step, "auto_approved": event.get("auto_approved") is True, "outcome": None, "duration_ms": None, "summary": None})
        elif kind == "tool_end":
            # By call id and whose it is, as the client pairs them: two specialists' calls can share an id.
            for step in reversed(self.steps):
                if step["outcome"] is None and step["call_id"] == event.get("call_id") and step["parent_call_id"] == event.get("parent_call_id"):
                    outcome = event.get("outcome")
                    step.update(outcome=outcome if outcome in ("error", "refused") else "ok", duration_ms=event.get("duration_ms"), summary=event.get("summary"))
                    break
        elif kind == "usage":
            self.usage = dict(event)

    def record(self) -> dict[str, Any]:
        # A call with no end did not finish: never shown as running, or as done.
        steps = [{**step, "outcome": step["outcome"] or "error"} for step in self.steps]
        return {"steps": steps, "worked_ms": int((time.monotonic() - self._started) * 1000), "usage": self.usage}


def merged(earlier: Mapping[str, Any] | None, later: dict[str, Any]) -> dict[str, Any]:
    """One turn's trail over an approval pause: the steps before it, then after; the times added; the usage of the run that ended it (it counts the whole turn)."""
    if not earlier:
        return later
    return {
        "steps": [*earlier.get("steps", []), *later["steps"]],
        "worked_ms": int(earlier.get("worked_ms") or 0) + later["worked_ms"],
        "usage": later["usage"] or earlier.get("usage"),
    }


async def _keep(tenant: str, thread_id: str, event: Mapping[str, Any], this: dict[str, Any], *, continuing: bool, waiting: bool | None) -> None:
    store = answer_trails.get()
    earlier = await store.take_open(tenant, thread_id)
    whole = merged(earlier if continuing else None, this)
    if event["type"] == "done" and (message_id := event.get("message_id")):
        if whole["steps"] or whole["usage"]:
            await store.keep(tenant, thread_id, message_id, whole)
    elif waiting is not False:
        # Paused, or an error whose pause could not be checked: kept open, for a resume to add to. A new turn discards it.
        await store.keep_open(tenant, thread_id, whole)


async def keep_trail(ctx: SecurityCtx, thread_id: str, event: Mapping[str, Any], trail: TurnTrail, *, continuing: bool, waiting: bool | None) -> None:
    """Files the trail of a run that ended on `event`. `continuing`: the run is a resume or a crash's continuation, so the turn's open trail is its start.
    `waiting`: whether the conversation is paused now, None when that is unknown. Never raises."""
    try:
        await asyncio.wait_for(_keep(ctx["tenant"], thread_id, event, trail.record(), continuing=continuing, waiting=waiting), KEEP_TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - a reopened answer shown without its steps is a small loss; the answer itself must still arrive
        metrics.agent_answer_trail_failed_total.labels(op="keep").inc()
        logger.warning("answer_trail_not_kept", extra={"error_class": type(exc).__name__})


async def open_trail(ctx: SecurityCtx, thread_id: str) -> dict[str, Any] | None:
    """What the turn paused at an approval did before it paused, for a page that opens the conversation while it waits (without it the pause looked like a turn that did
    nothing). Not removed: the resume still adds to it. None when there is none or it cannot be read: the pause must still show. Whether the caller may read the conversation is the caller's to check first."""
    try:
        return await answer_trails.get().peek_open(ctx["tenant"], thread_id)
    except Exception as exc:  # noqa: BLE001 - a pause shown without its steps is a small loss; one that will not show is not
        metrics.agent_answer_trail_failed_total.labels(op="read").inc()
        logger.warning("open_trail_unread", extra={"error_class": type(exc).__name__})
        return None


async def trails_by_message(ctx: SecurityCtx, thread_id: str) -> dict[str, dict[str, Any]]:
    """Every answer's trail in one conversation, `{message_id: trail}`. Empty when they cannot be read: the conversation itself must still open.
    Whether the caller may read the conversation is the caller's to check first."""
    try:
        return await answer_trails.get().trails(ctx["tenant"], thread_id)
    except Exception as exc:  # noqa: BLE001 - answers shown without their steps are a small loss; a conversation that will not open is not
        metrics.agent_answer_trail_failed_total.labels(op="read").inc()
        logger.warning("answer_trails_unread", extra={"error_class": type(exc).__name__})
        return {}
