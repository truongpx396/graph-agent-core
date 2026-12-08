"""Cron-callable watcher for a shared team mailbox (specs/033, `app/mailbox/watch.py` is the pass, this is the process around it).

Reads the mailbox (read-only), checks and sorts what is new, and starts a system run (`POST /v1/system-runs`, specs/032) in the domain that owns each kind of message. The agent
only ever works from the stored copy through a read-only tool, and every write a run asks for waits for an approver of that domain. Like the other jobs it is a fixed pipeline,
deliberately not run automatically: wire it to cron, e.g. `*/15 * * * * cd /path/to/graph-agent-core && python -m scripts.jobs.mail_watch`.

How it reaches the API: it signs in as the deployment's service account (a user of the tenant at the authorization server that holds a `SYSTEM_RUN_ROLES` role) with the same
headless authorization-code sign-in the Telegram bot uses, ONCE per run, and calls the API through the front door like any client. Nothing is stored between runs: no token, no
refresh token. A refused sign-in is never retried in a run (five wrong passwords lock the account) and ends the starts; the rows stay where they were.

Exit code: 0 for a pass that finished (even when a start was refused for the cap: the rows wait), 1 when the mailbox could not be read, the sign-in was refused or the API refused
the account, 2 when it is not configured (nothing was done). `--dry-run` lists what the mailbox would give, stores nothing and starts nothing: it is how an operator checks the credentials.
"""
import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx

from app.adapters.inbound.channels import oauth
from app.adapters.inbound.channels.door import make_http_client
from app.core import metrics
from app.core.config import settings
from app.mailbox import watch
from app.mailbox.watch import (
    Report,
    RunStarter,
    SignInRefusedError,
    StartResult,
    WatchConfig,
)
from app.platform import sql_store
from app.platform.job_runtime import scheduled_job
from app.ports.outbound import mail

logger = logging.getLogger(__name__)

_START_TIMEOUT_SECONDS = 30.0


def missing_settings() -> list[str]:
    """The settings a pass cannot do without, by name (never a value)."""
    needed = {
        "MAIL_WATCH_TENANT": settings.mail_watch_tenant,
        "MAIL_WATCH_MAILBOX": settings.mail_watch_mailbox,
        "MAIL_WATCH_USERNAME": settings.mail_watch_username,
        "MAIL_WATCH_PASSWORD": settings.mail_watch_password,
    }
    return [name for name, value in needed.items() if not value.strip()]


class ApiRunStarter:
    """`RunStarter` over HTTP: the front door in front of the API, as the service account. Signs in on the first start of a run and never again."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http
        self._tenant = settings.mail_watch_tenant.strip()
        self._token: str | None = None
        self._refused = False

    async def _access_token(self) -> str:
        if self._refused:  # a second try after a refusal is how a wrong password locks an account
            raise SignInRefusedError("refused earlier in this run")
        if self._token is None:
            try:
                tokens = await oauth.password_sign_in(
                    self._http,
                    settings.web_auth_issuer.strip().rstrip("/"),
                    client_id=f"api-{self._tenant}",
                    organization=self._tenant,
                    username=settings.mail_watch_username,
                    password=settings.mail_watch_password,
                    redirect_uri=f"http://localhost:{settings.channel_cli_callback_port}/callback",
                    scope=settings.web_auth_scope.strip(),
                    resource=settings.web_auth_audience.strip().rstrip("/"),
                )
            except oauth.SignInRefusedError as exc:
                self._refused = True
                logger.warning("mail_watch_signin_refused", extra={"reason": exc.reason})
                raise SignInRefusedError(exc.reason) from exc
            self._token = tokens.access_token
        return self._token

    async def start(self, *, domain: str, playbook: str, ref: str, labels: tuple[str, ...], autonomous: bool) -> StartResult:
        token = await self._access_token()
        try:
            reply = await self._http.post(
                f"{settings.channel_api_url.rstrip('/')}/v1/system-runs",
                json={"playbook": playbook, "ref": ref, "labels": list(labels), "autonomous": autonomous},
                headers={"Authorization": f"Bearer {token}", "X-Domain": domain},
                timeout=_START_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as exc:
            logger.warning("mail_watch_start_unreachable", extra={"error_class": type(exc).__name__})
            return "failed"
        if reply.status_code == 202:
            try:
                started = reply.json().get("started") is True
            except (ValueError, AttributeError):
                started = True  # accepted; the body only says whether it was new, and the run exists either way
            return "started" if started else "already_started"
        logger.info("mail_watch_start_refused", extra={"status": reply.status_code, "domain": domain})
        if reply.status_code == 429:
            return "limit"
        if reply.status_code in (401, 403):
            return "forbidden"
        if reply.status_code == 422:
            return "rejected"
        return "failed"


def exit_code(report: Report) -> int:
    if report.outcome == "not_configured":
        return 2
    return 0 if report.outcome == "ok" else 1


def counts(report: Report) -> dict[str, object]:
    """The report as `--json` prints it, for a program (the mail demo compares it with a scenario's expected counts): counts and closed words, like the digest."""
    return {
        "outcome": report.outcome, "stored": report.stored, "started": sum(report.routed.values()), "routed": dict(report.routed),
        "already_started": report.already_started, "held_back": len(report.alerts), "fell_through": report.unplaced, "skipped": report.skipped,
        "waiting": report.waiting, "start_failed": report.start_failed, "replied": report.replied, "resynced": report.resynced,
    }


def describe(report: Report) -> str:
    """What the operator sees on stdout: counts and closed words only, like the team's digest."""
    if report.outcome == "not_configured":
        if settings.mail_source == "mailpit":
            return "The mailbox is not configured: set MAILPIT_URL."
        return "The mailbox is not configured: set GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET and GMAIL_REFRESH_TOKEN."
    problem = {
        "source_failed": " The mailbox could not be read: see the `mail_watch_*_failed` log lines.",
        "signin_refused": " The service account could not sign in: nothing was started, and it will not be retried until the next run.",
        "start_refused": " The API refused the start: check SYSTEM_RUN_ROLES and SYSTEM_RUN_DOMAINS, and that every playbook in MAIL_ROUTES is a skill of its domain. The messages are kept.",
    }.get(report.outcome, "")
    cursor_note = " The mailbox no longer had the cursor, so a time window was scanned." if report.resynced else ""
    return f"{watch.digest_text(report)}{problem}{cursor_note}"


async def run_once(*, dry_run: bool, as_json: bool = False) -> int:
    absent = missing_settings()
    if absent:
        metrics.agent_mail_watch_runs_total.labels(outcome="not_configured").inc()
        print(f"The mail watcher is not configured: set {', '.join(absent)}.")
        return 2
    cfg = WatchConfig.from_settings(settings)
    now = datetime.now(UTC)
    try:
        if dry_run:
            found = await watch.peek(cfg, now=now)
            print(f"Dry run: {len(found.ids)} message(s) to read{', after losing the cursor' if found.resynced else ''}. Nothing was stored or started.")
            return 0
        async with make_http_client() as http:
            starter: RunStarter = ApiRunStarter(http)
            report = await watch.run_pass(cfg, starter, now=now)
        logger.info(
            "mail_watch_pass",
            extra={
                "outcome": report.outcome, "stored": report.stored, "fetched": report.fetched, "started": sum(report.routed.values()), "alerts": len(report.alerts),
                "unplaced": report.unplaced, "waiting": report.waiting, "start_failed": report.start_failed, "forgotten": report.forgotten, "replied": report.replied,
            },
        )
        print(json.dumps(counts(report)) if as_json else describe(report))
        return exit_code(report)
    except mail.MailNotConfiguredError:
        print(describe(Report(outcome="not_configured")))
        return 2
    except mail.MailSourceError as exc:  # only the dry run lets this out: a pass turns it into `source_failed`
        print(f"The mailbox could not be read: {exc}")
        return 1
    finally:
        await sql_store.close_pool()


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Read the team mailbox and start a system run for each message that belongs to a domain.")
    parser.add_argument("--dry-run", action="store_true", help="list what the mailbox would give; store and start nothing")
    parser.add_argument("--json", action="store_true", help="print the pass's counts as one JSON object instead of the digest (the mail demo reads it)")
    args = parser.parse_args(argv)
    with scheduled_job("agent-core-mail-watch"):
        code = asyncio.run(run_once(dry_run=args.dry_run, as_json=args.json))
    sys.exit(code)


if __name__ == "__main__":
    main()
