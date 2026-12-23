"""The finance-jobs process: one container that does, on its own, what the finance jobs did when a person ran them (`make finance-jobs-up`; docs/FINANCE_CONTROL.md).

Every tick (`FINANCE_JOBS_TICK_SECONDS`) it handles the files waiting in the drop folder (`finance_drop.py`). Every `FINANCE_JOBS_MAIL_EVERY_SECONDS` it runs one mail-watcher pass (`mail_watch.py`: a vendor's
bank-change email becomes a run in this domain). Once a day, at the first tick after `FINANCE_JOBS_DAILY_AT` (UTC), it starts the daily bank check for yesterday (`finance_daily_check.py`). The
tenant is `MAIL_WATCH_TENANT`'s, and the runs start through the front door as the same service account the mail watcher uses.

A task that raises, or runs past `TASK_TIMEOUT_SECONDS`, is counted (`agent_finance_jobs_errors_total`), logged and tried again at its next turn; the others and the loop go on. Nothing here is state that
matters: the reference of a run, the ids of a file's rows and the digest of a batch are what make a repeat harmless, so a restart at any moment repeats work and never doubles it. The container's health
check is the loop's heartbeat (`app/platform/worker_heartbeat.py`).

Exit code: 0 after a clean stop on SIGTERM or SIGINT, 2 when it is not configured (nothing was done).
"""
import asyncio
import contextlib
import logging
import signal
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from app.core import metrics
from app.core.config import settings
from app.platform import worker_heartbeat
from app.platform.job_runtime import scheduled_job
from scripts.jobs import finance_daily_check, finance_drop, mail_watch
from scripts.jobs.mail_weekly_review import missing_settings

logger = logging.getLogger(__name__)

QUEUE = "finance-jobs"
TASK_TIMEOUT_SECONDS = 240.0  # longer than a mail pass's fifty starts at their own 30-second limit would be, so the pass's own limits answer first


@dataclass
class State:
    last_mail: datetime | None = None
    checked: date | None = None  # the day the daily check was last started for (attempted: a refusal is retried by tomorrow's, the run's reference makes a repeat harmless)


def daily_time(raw: str) -> time | None:
    return time.fromisoformat(raw) if raw else None


def due(state: State, now: datetime, *, mail_every: int, daily_at: time | None, configured: bool) -> list[str]:
    """Which tasks are owed at `now`, in the order they run. The drop folder every tick; the mail pass and the daily check only when the service account is configured (they sign in)."""
    tasks = ["drop"]
    if not configured:
        return tasks
    if mail_every > 0 and (state.last_mail is None or (now - state.last_mail).total_seconds() >= mail_every):
        tasks.append("mail")
    if daily_at is not None and now.timetz().replace(tzinfo=None) >= daily_at and state.checked != now.date():
        tasks.append("check")
    return tasks


Task = Callable[[datetime], Awaitable[object]]


def tasks_for(tenant: str, attempts: dict[str, int]) -> dict[str, Task]:
    async def drop(now: datetime) -> object:
        return await finance_drop.process_inbox(tenant, attempts=attempts, now=now)

    async def mail(_now: datetime) -> object:
        return await mail_watch.run_once(dry_run=False)

    async def check(now: datetime) -> object:
        return await finance_daily_check.run_once(dry_run=False, now=now)

    return {"drop": drop, "mail": mail, "check": check}


async def tick(state: State, now: datetime, tasks: dict[str, Task], *, configured: bool) -> list[str]:
    """Runs what is owed at `now` and returns the names it ran. A task's failure is its own."""
    ran = []
    for name in due(state, now, mail_every=settings.finance_jobs_mail_every_seconds, daily_at=daily_time(settings.finance_jobs_daily_at), configured=configured):
        worker_heartbeat.beat(QUEUE, "tick")  # one loop, one heartbeat: the health check wants every heartbeat file fresh, and a daily task's would not be
        if name == "mail":
            state.last_mail = now
        elif name == "check":
            state.checked = now.date()
        try:
            await asyncio.wait_for(tasks[name](now), timeout=TASK_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001 - one task failing (the store, the API, the mailbox) must not stop the others or the loop: it is counted, logged, and owed again at its next turn
            metrics.agent_finance_jobs_errors_total.labels(task=name).inc()
            logger.warning("finance_jobs_task_failed", extra={"task": name, "error_class": type(exc).__name__})
        ran.append(name)
        worker_heartbeat.beat(QUEUE, "tick")
    return ran


async def serve(stop: asyncio.Event) -> int:
    tenant = settings.mail_watch_tenant.strip()
    absent = missing_settings()
    if not tenant:
        print("The finance jobs are not configured: set MAIL_WATCH_TENANT (the tenant whose files, mail and checks these are).")
        return 2
    configured = not absent
    if not configured:
        logger.warning("finance_jobs_partly_configured", extra={"missing": absent})  # the drop folder still takes files; the mail pass and the daily check need the service account
    state, tasks = State(), tasks_for(tenant, {})
    logger.info("finance_jobs_started", extra={"tenant": tenant, "mail": configured, "tick_seconds": settings.finance_jobs_tick_seconds})
    while not stop.is_set():
        worker_heartbeat.beat(QUEUE, "tick")
        await tick(state, datetime.now(UTC), tasks, configured=configured)
        with contextlib.suppress(TimeoutError):  # the tick elapsed: look at the folder again
            await asyncio.wait_for(stop.wait(), timeout=settings.finance_jobs_tick_seconds)
    return 0


async def _run() -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    return await serve(stop)


def main() -> None:
    with scheduled_job("finance-jobs"):
        code = asyncio.run(_run())
    sys.exit(code)


if __name__ == "__main__":
    main()
