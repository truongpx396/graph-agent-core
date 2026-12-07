"""Cron-callable start of the weekly mailbox review (specs/033 "Scenario B"; playbook `mail-weekly-review`, a skill of the ops domain).

A run of the week's review is a system run like any other (specs/032): this job signs in as the same service account the mail watcher uses, once, and calls `POST /v1/system-runs`
through the front door with the playbook's name and a reference, in the `ops` domain. The agent then reads the week through its own three read-only tools and ends with ONE team post
that waits for an approver of ops (Principle II); this process reads no mail and writes nothing itself. Wire it to cron for Monday morning, after the watcher's last pass:
`0 9 * * 1 cd /path/to/graph-agent-core && python -m scripts.jobs.mail_weekly_review`.

The reference is the ISO week (UTC) the job runs in, e.g. `2026-W50`. The API derives the run's conversation from tenant, domain, playbook and reference, so a rerun the same week
(a retry after a failure, an operator's second try) finds the run it already started and starts nothing (`already_started`), and the next Monday is a new reference.

Settings: the watcher's own (`MAIL_WATCH_TENANT`, `MAIL_WATCH_USERNAME`, `MAIL_WATCH_PASSWORD`; the mailbox address is not needed, nothing here reads the mailbox) and the API's
`SYSTEM_RUN_ROLES` and `SYSTEM_RUN_DOMAINS`, which must name `ops`. Exit code: 0 when a run was started or already existed, 1 when the sign-in was refused or the API did not start it, 2 when not
configured (nothing was done). `--dry-run` prints what it would start and calls nothing.
"""
import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from app.adapters.inbound.channels.door import make_http_client
from app.core import metrics
from app.core.config import settings
from app.mailbox.watch import SignInRefusedError
from app.platform.job_runtime import scheduled_job
from scripts.jobs.mail_watch import ApiRunStarter

logger = logging.getLogger(__name__)

DOMAIN = "ops"
PLAYBOOK = "mail-weekly-review"


def week_ref(now: datetime) -> str:
    """The reference of the review held in `now`'s ISO week (UTC): `2026-W50`. Letters, digits and a hyphen, which is what a reference may be (`app/core/system_runs.py`)."""
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def missing_settings() -> list[str]:
    needed = {
        "MAIL_WATCH_TENANT": settings.mail_watch_tenant,
        "MAIL_WATCH_USERNAME": settings.mail_watch_username,
        "MAIL_WATCH_PASSWORD": settings.mail_watch_password,
    }
    return [name for name, value in needed.items() if not value.strip()]


_SAID = {
    "started": "The weekly review of {ref} was started.",
    "already_started": "The weekly review of {ref} had already been started: nothing new was started.",
    "limit": "The API refused the start for the tenant's cap on runs (SYSTEM_RUN_MAX_PER_HOUR or SYSTEM_RUN_MAX_OPEN): people have not answered the runs that wait. Run it again once they have.",
    "forbidden": "The API refused the service account: check SYSTEM_RUN_ROLES and that SYSTEM_RUN_DOMAINS names ops.",
    "rejected": f"The API refused the request itself: the {PLAYBOOK} skill is missing from the ops domain.",
    "failed": "The API did not answer or failed: see the `mail_watch_start_*` log lines. Run it again.",
}
_EXIT = {"started": 0, "already_started": 0}


async def run_once(*, dry_run: bool, now: datetime | None = None) -> int:
    ref = week_ref(now or datetime.now(UTC))
    absent = missing_settings()
    if absent:
        metrics.agent_mail_review_runs_total.labels(outcome="not_configured").inc()
        print(f"The weekly review is not configured: set {', '.join(absent)}.")
        return 2
    if dry_run:
        print(f"Dry run: would start the {PLAYBOOK} playbook in {DOMAIN} for {ref}. Nothing was started.")
        return 0
    async with make_http_client() as http:
        try:
            result = await ApiRunStarter(http).start(domain=DOMAIN, playbook=PLAYBOOK, ref=ref, labels=(), autonomous=False)  # the post waits for an approver: no autonomy is asked
        except SignInRefusedError:
            metrics.agent_mail_review_runs_total.labels(outcome="signin_refused").inc()
            print("The service account could not sign in: nothing was started, and it is not retried until the next run.")
            return 1
    metrics.agent_mail_review_runs_total.labels(outcome=result).inc()
    logger.info("mail_weekly_review", extra={"outcome": result, "ref": ref})
    print(_SAID[result].format(ref=ref))
    return _EXIT.get(result, 1)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Start the weekly review of the team mailbox as a system run in the ops domain.")
    parser.add_argument("--dry-run", action="store_true", help="print what would be started; call nothing")
    args = parser.parse_args(argv)
    with scheduled_job("agent-core-mail-weekly-review"):
        code = asyncio.run(run_once(dry_run=args.dry_run))
    sys.exit(code)


if __name__ == "__main__":
    main()
