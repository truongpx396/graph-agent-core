"""The finance-jobs loop (scripts/jobs/finance_jobs.py): which tasks are owed when, that one failing task never stops the others, and that it stops cleanly.

The tasks themselves are tested where they live (`test_finance_drop.py`, `test_mail_watch.py`, `test_finance_daily_check.py`); here they are stand-ins that record their calls."""
import asyncio
from datetime import UTC, datetime, time

import pytest

from app.core import metrics
from app.core.config import settings
from scripts.jobs import finance_jobs as jobs
from tests.conftest import metric_value

NINE = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def at(hour: int, minute: int = 0, day: int = 14) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def owed(state: jobs.State, now: datetime, *, mail_every: int = 300, daily_at: str = "01:30", configured: bool = True) -> list[str]:
    return jobs.due(state, now, mail_every=mail_every, daily_at=jobs.daily_time(daily_at), configured=configured)


def test_the_drop_folder_is_looked_at_every_tick_and_a_first_tick_also_runs_the_mail_pass_and_the_daily_check():
    assert owed(jobs.State(), NINE) == ["drop", "mail", "check"]


def test_the_mail_pass_waits_for_its_interval_and_the_daily_check_runs_once_a_day():
    state = jobs.State(last_mail=at(9, 0), checked=NINE.date())

    assert owed(state, at(9, 4, 14)) == ["drop"], "four minutes after the last pass, and today's check is done"
    assert owed(state, at(9, 5)) == ["drop", "mail"], "the interval has passed"
    assert owed(state, at(0, 10, 15)) == ["drop", "mail"], "after midnight, before 01:30: tomorrow's check is not owed yet"
    assert owed(state, at(1, 30, 15)) == ["drop", "mail", "check"]


def test_a_mail_interval_of_zero_and_an_empty_daily_time_leave_both_to_the_hosts_cron():
    assert owed(jobs.State(), NINE, mail_every=0, daily_at="") == ["drop"]


def test_without_the_service_account_only_the_drop_folder_runs_because_the_others_sign_in():
    assert owed(jobs.State(), NINE, configured=False) == ["drop"]


def test_the_daily_time_is_read_as_utc_and_an_empty_one_is_none():
    assert jobs.daily_time("01:30") == time(1, 30) and jobs.daily_time("") is None


class Tasks(dict):
    def __init__(self, fail: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.calls: list[str] = []
        for name in ("drop", "mail", "check"):
            self[name] = self._make(name, name in fail)

    def _make(self, name: str, fails: bool):
        async def task(_now: datetime) -> object:
            self.calls.append(name)
            if fails:
                raise ConnectionError("down")
            return 0

        return task


async def test_a_tick_runs_what_is_owed_in_order_and_remembers_it():
    state, tasks = jobs.State(), Tasks()

    ran = await jobs.tick(state, NINE, tasks, configured=True)

    assert ran == tasks.calls == ["drop", "mail", "check"]
    assert state.last_mail == NINE and state.checked == NINE.date()
    assert await jobs.tick(state, at(9, 0, 14), tasks, configured=True) == ["drop"], "the same minute again: only the folder"


async def test_a_task_that_raises_is_counted_and_the_others_still_run():
    before = metric_value(metrics.agent_finance_jobs_errors_total, task="mail")
    tasks = Tasks(fail=("mail",))

    ran = await jobs.tick(jobs.State(), NINE, tasks, configured=True)

    assert ran == ["drop", "mail", "check"] and tasks.calls == ["drop", "mail", "check"]
    assert metric_value(metrics.agent_finance_jobs_errors_total, task="mail") == before + 1


async def test_a_failed_pass_is_not_owed_again_until_its_next_turn_so_a_down_mailbox_is_not_hammered():
    state, tasks = jobs.State(), Tasks(fail=("mail", "check"))
    await jobs.tick(state, NINE, tasks, configured=True)
    tasks.calls.clear()

    await jobs.tick(state, at(9, 0), tasks, configured=True)

    assert tasks.calls == ["drop"]


async def test_a_task_that_runs_too_long_is_counted_as_failed_and_does_not_hold_the_loop(monkeypatch):
    monkeypatch.setattr(jobs, "TASK_TIMEOUT_SECONDS", 0.05)
    before = metric_value(metrics.agent_finance_jobs_errors_total, task="drop")

    async def slow(_now: datetime) -> object:
        await asyncio.sleep(5)
        return 0

    tasks = Tasks()
    tasks["drop"] = slow

    ran = await jobs.tick(jobs.State(), NINE, tasks, configured=True)

    assert ran == ["drop", "mail", "check"]
    assert metric_value(metrics.agent_finance_jobs_errors_total, task="drop") == before + 1


async def test_it_is_not_configured_without_a_tenant_and_does_nothing(monkeypatch, capsys):
    monkeypatch.setattr(settings, "mail_watch_tenant", "")

    assert await jobs.serve(asyncio.Event()) == 2
    assert "MAIL_WATCH_TENANT" in capsys.readouterr().out


async def test_the_loop_runs_until_told_to_stop_and_stops_cleanly(monkeypatch):
    for name, value in {"mail_watch_tenant": "ecorp", "mail_watch_username": "svc", "mail_watch_password": "pw", "mail_watch_mailbox": "team@example.test", "finance_jobs_tick_seconds": 1,
                        "finance_jobs_daily_at": "00:00"}.items():  # `serve` reads the real clock: at the default 01:30 this failed from midnight to 01:30 UTC
        monkeypatch.setattr(settings, name, value)
    tasks = Tasks()
    monkeypatch.setattr(jobs, "tasks_for", lambda _tenant, _attempts: tasks)
    stop = asyncio.Event()
    server = asyncio.create_task(jobs.serve(stop))

    await asyncio.sleep(0.05)
    stop.set()

    assert await asyncio.wait_for(server, timeout=2) == 0
    assert tasks.calls[:3] == ["drop", "mail", "check"], "the first tick ran everything that was owed"


@pytest.mark.parametrize("raw", ["24:00", "1:30", "01:60", "noon"])
def test_a_daily_time_that_is_not_a_time_is_refused_by_the_settings(raw):
    from app.core.config import Settings

    with pytest.raises(ValueError, match="FINANCE_JOBS_DAILY_AT"):
        Settings(_env_file=None, finance_jobs_daily_at=raw)
