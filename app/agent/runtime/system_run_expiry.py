"""Cancelling the team runs nobody answered (specs/032, constitution 5.0.0 Principle II: "a pause nobody answers within the operator's window is cancelled, never approved").

An operator's job (`scripts/jobs/expire_system_runs.py`) reads the runs that have been paused or running for `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` since their last message and
cancels each by the same path `POST /chat/cancel` takes for a paused run (`stream.cancel_run`): the gate takes its abort edge, so the gated action never runs and the model is
never called. It does not approve anything and does not publish to the queue (the API stays its only producer).

The window runs from the run's LAST MESSAGE, not from its pause: an approver's answer does not renew it, a message on the thread does. A run answered late in its window and paused
again soon after is cancelled at the window's end; that is the safe direction, and the team channel is told.
"""
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.agent.runtime import sessions
from app.agent.runtime.core import bind_domain
from app.agent.runtime.stream import cancel_run
from app.core import metrics
from app.core.config import settings
from app.core.security import SecurityCtx
from app.core.system_runs import StartRules
from app.ports.outbound.notify import team_channel
from app.ports.outbound.sessions import session_store

logger = logging.getLogger(__name__)

SWEEP_BATCH_SIZE = 100
NOTICE_CHANNEL = "team-approvals"


@dataclass(frozen=True)
class ExpiryResult:
    cancelled: int  # paused runs the sweep cancelled
    cleared: int  # marks with nothing paused behind them (a run that ended or died), cleared so they stop counting against the cap
    failed: int  # runs it could not cancel; left as they were and found again by the next sweep
    dry_run: bool = False


async def cancel_unanswered(*, now: datetime | None = None, limit: int = SWEEP_BATCH_SIZE, dry_run: bool = False) -> ExpiryResult:
    """One batch, oldest first. Run it again for more (`limit` is a ceiling per run, so one sweep cannot hold a worker's graph for long)."""
    before = (now or datetime.now(UTC)) - timedelta(hours=StartRules.from_settings(settings).expiry_hours)
    rows = await session_store.get().list_expired_waiting(before, limit)
    if dry_run:
        return ExpiryResult(cancelled=len(rows), cleared=0, failed=0, dry_run=True)
    cancelled = cleared = failed = 0
    for row in rows:
        ctx: SecurityCtx = {"tenant": row["tenant"], "principal": row["principal"], "claims": {}}  # the run's owner: the service account
        domain = row["domain"]
        try:
            with bind_domain(domain):
                done = await cancel_run(row["thread_id"], ctx)
            if not done:
                # Nothing is paused behind the mark: the run ended or died without settling it. Clearing it frees the cap; nothing was cancelled.
                await sessions.mark_approval_waiting(ctx, row["thread_id"], waiting=False, domain=domain)
                cleared += 1
                continue
        except Exception as exc:  # noqa: BLE001 - one run's failure must not stop the others: counted in the result, logged by class, found again next time
            failed += 1
            logger.warning("system_run_expiry_failed", extra={"error_class": type(exc).__name__, "thread_id": row["thread_id"]})
            continue
        cancelled += 1
        metrics.agent_system_run_total.labels(outcome="expired").inc()
        logger.info("system_run_expired", extra={"thread_id": row["thread_id"], "domain": domain})
        await team_channel.get().post(
            NOTICE_CHANNEL,
            f"A team run in {domain} was cancelled: nobody answered it in time ({row['title']}). Nothing was approved. Its item was not processed.",
            tenant=row["tenant"],
            domain=domain,
            thread_id=row["thread_id"],
        )
    return ExpiryResult(cancelled=cancelled, cleared=cleared, failed=failed)
