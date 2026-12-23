"""Screens a payment batch for the team (docs/TOOL_PATTERNS.md 190): `make finance-batch ARGS="batch.csv --by maya"`.

The same screen as `make finance-screen`, plus what makes it the team's: the batch is KEPT under its digest (`fin_payment_batches`), the team channel is TOLD (a Slack message through the tenant's connectors
and a notice in the web client: critical when the batch is not safe, and it names line numbers and finding codes, never a payee or an account from the file), and a system run of the `payment-batch-screen`
playbook is STARTED in the finance domain when it is not safe, so the controller has the worklist and can ask the assistant about it. A safe batch starts no run: there is nothing to explain.

The run is a system run like the nightly close (specs/032): this job signs in as the same service account the mail watcher uses and calls `POST /v1/system-runs` through the front door, with the reference
`batch-<digest>`. The API derives the conversation from it, so the same file submitted again finds the run it started and starts nothing (`already_started`). The tenant is `MAIL_WATCH_TENANT`'s.
Settings: `MAIL_WATCH_TENANT`, `MAIL_WATCH_USERNAME`, `MAIL_WATCH_PASSWORD`, and the API's `SYSTEM_RUN_ROLES` and `SYSTEM_RUN_DOMAINS`, which must name `finance`.
Exit code: 0 when the batch is safe, 1 when it is not (or the run could not be started), 2 when not configured or the file cannot be read as a payment batch. `--dry-run` screens and prints, writing
and telling nothing.
"""
import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from app.adapters.inbound.channels.door import make_http_client
from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.rules.payment_files import BatchFileError
from app.domains.finance.usecases import notice_text, report
from app.mailbox.watch import SignInRefusedError
from app.platform.job_runtime import scheduled_job
from app.ports.outbound.notify import team_channel
from scripts.jobs.mail_watch import ApiRunStarter
from scripts.jobs.mail_weekly_review import missing_settings

logger = logging.getLogger(__name__)

DOMAIN = "finance"
PLAYBOOK = "payment-batch-screen"
CHANNEL = "finance-payments"


def batch_ref(digest: str) -> str:
    """`batch-3f2a9c1b04de`: letters, digits and hyphens, which is what a reference may be (`app/core/system_runs.py`), and the one thing the playbook reads the batch from."""
    return f"batch-{digest}"


_SAID = {
    "started": "A screening run was started for {ref}.",
    "already_started": "A screening run for {ref} had already been started: nothing new was started.",
    "limit": "The API refused the run for the tenant's cap on runs (SYSTEM_RUN_MAX_PER_HOUR or SYSTEM_RUN_MAX_OPEN): people have not answered the runs that wait.",
    "forbidden": "The API refused the service account: check SYSTEM_RUN_ROLES and that SYSTEM_RUN_DOMAINS names finance.",
    "rejected": f"The API refused the request itself: the {PLAYBOOK} skill is missing from the finance domain.",
    "failed": "The API did not answer or failed: see the `mail_watch_start_*` log lines. Run it again.",
}


async def run_once(path: Path, *, by: str, dry_run: bool) -> int:
    absent = missing_settings()
    if absent:
        print(f"The batch screen is not configured: set {', '.join(absent)}.")
        return 2
    tenant = settings.mail_watch_tenant
    try:
        if dry_run:
            lines, verdict = await usecases.screen_file(tenant, path.name, path.read_bytes())
        else:
            submitted = await usecases.submit_batch(tenant, by, path.name, path.read_bytes())
            lines, verdict = list(submitted.batch.lines), submitted.verdict
    except BatchFileError as exc:
        print(f"{path.name} cannot be read as a payment batch: {exc}")
        return 2
    print(report(lines, verdict, only_flagged=True))
    if dry_run:
        print(f"Dry run: would tell the team and {'start the ' + PLAYBOOK + ' run for ' + batch_ref(verdict.digest) if not verdict.safe else 'start no run (the batch is safe)'}. Nothing was kept or sent.")
        return 0 if verdict.safe else 1
    await team_channel.get().post(CHANNEL, notice_text(verdict, by), tenant=tenant, domain=DOMAIN, severity="info" if verdict.safe else "critical")
    if verdict.safe:
        return 0
    async with make_http_client() as http:
        try:
            result = await ApiRunStarter(http).start(domain=DOMAIN, playbook=PLAYBOOK, ref=batch_ref(verdict.digest), labels=(), autonomous=False)
        except SignInRefusedError:
            print("The service account could not sign in: the team was told, no run was started, and it is not retried.")
            return 1
    logger.info("finance_batch_screen", extra={"outcome": result, "ref": batch_ref(verdict.digest)})
    print(_SAID[result].format(ref=batch_ref(verdict.digest)))
    return 1


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Screen a payment batch, keep it, tell the team and start the screening run.")
    parser.add_argument("file", type=Path, help="a CSV or a pain.001 file")
    parser.add_argument("--by", required=True, help="who submits the batch (kept with it and named in the notice)")
    parser.add_argument("--dry-run", action="store_true", help="screen and print; keep nothing, tell nobody, start nothing")
    args = parser.parse_args(argv)
    with scheduled_job("finance-batch-screen"):
        code = asyncio.run(run_once(args.file, by=args.by, dry_run=args.dry_run))
    sys.exit(code)


if __name__ == "__main__":
    main()
