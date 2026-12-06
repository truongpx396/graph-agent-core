"""Cron-callable sweep that cancels the team runs nobody answered (specs/032, app/agent/runtime/system_run_expiry.py, constitution 5.0.0 Principle II).

A system run (a mail watcher's event worked by the agent) pauses at every write for an approver of its domain. A pause nobody answers for `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` since the
run's last message is cancelled here: the gated action never runs, the model is never called, and the team channel is told. It never approves anything, and it does not publish to
the queue (the API is its only producer). Like the other sweeps it is a fixed pipeline, deliberately not run automatically: wire it to cron, e.g.
`*/30 * * * * cd /path/to/graph-agent-core && python -m scripts.jobs.expire_system_runs`.

`--dry-run` counts what it would cancel and changes nothing. One run handles at most one batch (oldest first): run it again for more.
"""
import argparse
import asyncio
import logging
from collections.abc import Sequence

from app.agent.runtime.system_run_expiry import (
    SWEEP_BATCH_SIZE,
    ExpiryResult,
    cancel_unanswered,
)
from app.platform.job_runtime import scheduled_job
from app.ports.outbound.checkpointing import checkpointing

logger = logging.getLogger(__name__)


async def run_sweep(*, dry_run: bool = False) -> ExpiryResult:
    """One batch. The checkpointer is opened on this loop for a real run (cancelling a pause reads and writes its checkpoint) and closed after it; a dry run reads only the session directory."""
    if dry_run:
        result = await cancel_unanswered(dry_run=True)
    else:
        await checkpointing.get().open()
        try:
            result = await cancel_unanswered()
        finally:
            await checkpointing.get().close()
    logger.info(
        "system_runs_expired",
        extra={"cancelled": result.cancelled, "cleared": result.cleared, "failed": result.failed, "dry_run": dry_run},
    )
    return result


def describe(result: ExpiryResult) -> str:
    """What the operator sees on stdout."""
    if result.dry_run:
        return f"Would cancel {result.cancelled} unanswered team run(s)." if result.cancelled else "Nothing to cancel."
    lines = [f"Cancelled {result.cancelled} unanswered team run(s)." if result.cancelled else "Nothing to cancel."]
    if result.cleared:
        lines.append(f"{result.cleared} had nothing paused behind their mark (the run ended or died): the mark was cleared, nothing was cancelled.")
    if result.failed:
        lines.append(f"{result.failed} could not be cancelled and were left as they were: see the `system_run_expiry_failed` log lines.")
    if result.cancelled + result.cleared + result.failed >= SWEEP_BATCH_SIZE:
        lines.append(f"That is this run's ceiling ({SWEEP_BATCH_SIZE}), so more may remain: run it again.")
    return " ".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Cancel team runs whose pause nobody answered within SYSTEM_RUN_PAUSE_EXPIRY_HOURS.")
    parser.add_argument("--dry-run", action="store_true", help="count what would be cancelled and change nothing")
    args = parser.parse_args(argv)
    with scheduled_job("agent-core-expire-system-runs"):
        print(describe(asyncio.run(run_sweep(dry_run=args.dry_run))))


if __name__ == "__main__":
    main()
