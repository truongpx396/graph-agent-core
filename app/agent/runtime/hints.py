"""Telling the pages that may read a conversation that a turn started or ended in it (specs/035; `app/ports/outbound/hints.py`).

Called by the worker: `started` right after it has published the "started" event (the first event a reader of the conversation can see, so a page that asks
`GET /chat/sessions/{id}/live` the moment it hears is answered), `settled` when the job is over, however it ended. It never raises and never waits long: a hint is a
notification beside a turn, so a failed one is counted (`agent_hint_published_total`) and logged by class and the turn is exactly as before. A page that missed one learns
at its next safety poll.

Who hears is `app/core/hint_audience.py`: the conversation's owner, and the people who may read it as a team. The owner and whether it is the team's are read from the
conversation's row (the job's own ctx may be a teammate's), one lookup per hint.
"""
import asyncio
import logging

from app.agent.runtime import sessions
from app.agent.runtime.core import current_domain
from app.core import hint_audience, metrics
from app.core.config import HINTS_ENABLED
from app.core.security import SecurityCtx, valid_ctx
from app.ports.outbound.hints import Hint, HintKind, hint_bus
from app.ports.outbound.sessions import session_store

PUBLISH_TIMEOUT_SECONDS = 2.0  # the lookup and the publish together: a worker is never held up longer than this by a notification

logger = logging.getLogger(__name__)


async def announce(ctx: SecurityCtx | None, thread_id: str, kind: HintKind) -> None:
    """One hint about this conversation, on the domain whose graph ran the job. Nothing at all while hints are off."""
    if not HINTS_ENABLED or not valid_ctx(ctx) or not thread_id:
        return
    domain = current_domain()
    outcome = "sent"
    try:
        async with asyncio.timeout(PUBLISH_TIMEOUT_SECONDS):
            ref = await session_store.get().find(ctx["tenant"], thread_id, domain)
            if ref is None:
                outcome = "no_session"
            else:
                channels = hint_audience.publish_channels(
                    sessions.access_rules(), tenant=ctx["tenant"], domain=domain, owner=ref.principal, conversation_shared=ref.shared
                )
                if channels:
                    await hint_bus.get().publish(channels, Hint(kind, thread_id, domain))
                else:
                    outcome = "no_audience"
    except Exception as exc:  # noqa: BLE001 - a notification beside a turn: counted, never a failure of the job that sent it
        outcome = "failed"
        logger.warning("turn_hint_failed", extra={"kind": kind, "error_class": type(exc).__name__})
    metrics.agent_hint_published_total.labels(kind=kind, outcome=outcome).inc()
