"""Cron-callable start of the daily bank check (docs/FINANCE_CONTROL.md; playbook `daily-bank-check`, a skill of the finance domain).

The check is a system run like any other (specs/032): this job signs in as the same service account the mail watcher uses, once, and calls `POST /v1/system-runs` through the front
door with the playbook's name and a reference, in the `finance` domain. The agent then reads the ledger through its own read-only tools, proposes holds on invoices entered twice, and
leaves the controller one worklist; every hold waits for an approver of finance (Principle II). This process reads no ledger and writes nothing itself. Wire it to cron after the bank
statement is loaded (`make finance-statement`): `30 1 * * * cd /path/to/graph-agent-core && python -m scripts.jobs.finance_daily_check`; the finance-jobs container runs it itself at `FINANCE_JOBS_DAILY_AT`.

The reference is `check-YYYY-MM-DD` for the day being checked, by default yesterday (UTC). The API derives the run's conversation from tenant, domain, playbook and reference, so a rerun for
the same day (a retry after a failure, an operator's second try) finds the run it already started and starts nothing (`already_started`); `--date` checks an earlier day. A statement file that lands
starts its own run, `check-YYYY-MM-DD-<id>` (`finance_drop.py`), so the same playbook answers both.

Settings: the watcher's service account (`MAIL_WATCH_TENANT`, `MAIL_WATCH_USERNAME`, `MAIL_WATCH_PASSWORD`; no mailbox is read) and the API's `SYSTEM_RUN_ROLES` and
`SYSTEM_RUN_DOMAINS`, which must name `finance`. Exit code: 0 when a run was started or already existed, 1 when the sign-in was refused or the API did not start it, 2 when not configured
(nothing was done). `--dry-run` prints what it would start and calls nothing.
"""
import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

from app.adapters.inbound.channels.door import make_http_client
from app.core import metrics
from app.mailbox.watch import SignInRefusedError
from app.platform.job_runtime import scheduled_job
from scripts.jobs.mail_watch import ApiRunStarter
from scripts.jobs.mail_weekly_review import missing_settings

logger = logging.getLogger(__name__)

DOMAIN = "finance"
PLAYBOOK = "daily-bank-check"


def close_ref(day: date) -> str:
    """`check-2026-11-30`: letters, digits and hyphens, which is what a reference may be (`app/core/system_runs.py`), and the one thing the playbook reads the period from."""
    return f"check-{day.isoformat()}"


def day_to_close(now: datetime) -> date:
    """The night's close is of the day that just ended, in UTC."""
    return now.date() - timedelta(days=1)


_SAID = {
    "started": "The close of {ref} was started.",
    "already_started": "The close of {ref} had already been started: nothing new was started.",
    "limit": "The API refused the start for the tenant's cap on runs (SYSTEM_RUN_MAX_PER_HOUR or SYSTEM_RUN_MAX_OPEN): people have not answered the runs that wait. Run it again once they have.",
    "forbidden": "The API refused the service account: check SYSTEM_RUN_ROLES and that SYSTEM_RUN_DOMAINS names finance.",
    "rejected": f"The API refused the request itself: the {PLAYBOOK} skill is missing from the finance domain.",
    "failed": "The API did not answer or failed: see the `mail_watch_start_*` log lines. Run it again.",
}
_EXIT = {"started": 0, "already_started": 0}


async def run_once(*, dry_run: bool, day: date | None = None, now: datetime | None = None) -> int:
    ref = close_ref(day or day_to_close(now or datetime.now(UTC)))
    absent = missing_settings()
    if absent:
        metrics.agent_finance_check_runs_total.labels(outcome="not_configured").inc()
        print(f"The daily bank check is not configured: set {', '.join(absent)}.")
        return 2
    if dry_run:
        print(f"Dry run: would start the {PLAYBOOK} playbook in {DOMAIN} for {ref}. Nothing was started.")
        return 0
    async with make_http_client() as http:
        try:
            result = await ApiRunStarter(http).start(domain=DOMAIN, playbook=PLAYBOOK, ref=ref, labels=(), autonomous=False)  # every hold waits for an approver: no autonomy is asked
        except SignInRefusedError:
            metrics.agent_finance_check_runs_total.labels(outcome="signin_refused").inc()
            print("The service account could not sign in: nothing was started, and it is not retried until the next run.")
            return 1
    metrics.agent_finance_check_runs_total.labels(outcome=result).inc()
    logger.info("finance_daily_check", extra={"outcome": result, "ref": ref})
    print(_SAID[result].format(ref=ref))
    return _EXIT.get(result, 1)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Start the daily bank check as a system run in the finance domain.")
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="the day to check, YYYY-MM-DD (default: yesterday, UTC)")
    parser.add_argument("--dry-run", action="store_true", help="print what would be started; call nothing")
    args = parser.parse_args(argv)
    with scheduled_job("finance-daily-check"):
        code = asyncio.run(run_once(dry_run=args.dry_run, day=args.date))
    sys.exit(code)


if __name__ == "__main__":
    main()
