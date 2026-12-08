"""Telling a channel that a conversation is waiting for its person (specs/030; `app/ports/outbound/approval_hints.py`).

Also how a team run that stopped before it finished is told (`announce_stopped`, RUNTIME_PATTERNS.md 163).

Called by the worker after it has published a turn's `approval_required` event, so a hint never delays the event the person's own client is waiting for. It never raises:
a failed hint is counted (`agent_approval_hint_total{outcome="failed"}`) and logged by class, and the pause is exactly as answerable in the chat as it was.
"""
import logging

from app.agent.runtime import system_runs
from app.agent.runtime.core import current_domain
from app.core import metrics
from app.core.security import SecurityCtx, valid_ctx
from app.ports.outbound.approval_hints import approval_hints

logger = logging.getLogger(__name__)


async def announce(ctx: SecurityCtx | None, thread_id: str) -> None:
    """One hint for this person's paused conversation, on the domain whose graph ran the turn. A team run (specs/032) has no person to hint, its owner being a service
    account: its pause goes to the tenant's team channel instead."""
    if not valid_ctx(ctx) or not thread_id:
        return
    try:
        if not await system_runs.announce_pause(ctx, thread_id, current_domain()):
            await approval_hints.get().announce(ctx["tenant"], ctx["principal"], thread_id, current_domain())
    except Exception as exc:  # noqa: BLE001 - a notification beside a saved pause: counted, never a failure of the turn that paused
        metrics.agent_approval_hint_total.labels(outcome="failed").inc()
        logger.warning("approval_hint_failed", extra={"error_class": type(exc).__name__})
        return
    metrics.agent_approval_hint_total.labels(outcome="sent").inc()


async def announce_stopped(ctx: SecurityCtx | None, thread_id: str, reason: str) -> None:
    """A team run whose turn ended on an error is posted to the team channel as critical (`system_runs.announce_stopped`); anything else is left alone. Never raises:
    the turn's error event is already published, and a failed notice is counted and logged by class."""
    if not valid_ctx(ctx) or not thread_id:
        return
    try:
        await system_runs.announce_stopped(ctx, thread_id, current_domain(), reason)
    except Exception as exc:  # noqa: BLE001 - a notice beside an ended turn: counted, never a failure of the turn
        metrics.agent_system_run_total.labels(outcome="stop_notice_failed").inc()
        logger.warning("system_run_stop_notice_failed", extra={"error_class": type(exc).__name__})
