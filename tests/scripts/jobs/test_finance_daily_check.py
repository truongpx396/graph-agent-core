"""The job that starts the daily bank check (scripts/jobs/finance_daily_check.py, docs/FINANCE_CONTROL.md).

Held here: the run is asked for in the finance domain with a playbook that domain really has and a reference the API accepts, the reference names the day that just ended (so a rerun for
the same day starts nothing and tomorrow starts one), no autonomy and no labels are asked for (a hold waits for an approver), a refused sign-in is one attempt and exit 1, and each
answer of the API becomes the word and the exit code a cron job's owner sees. The HTTP starter itself is `test_mail_watch.py`'s."""
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.core import metrics
from app.core.config import settings
from app.core.system_runs import valid_playbook, valid_ref
from app.mailbox.watch import SignInRefusedError
from scripts.jobs import finance_daily_check as job
from tests.conftest import metric_value

ONE_AM = datetime(2026, 12, 1, 1, 30, tzinfo=UTC)


@pytest.fixture
def configured(monkeypatch):
    for name, value in {"mail_watch_tenant": "acme", "mail_watch_username": "svc-mail", "mail_watch_password": "pw-not-printed"}.items():
        monkeypatch.setattr(settings, name, value)


class _Starter:
    calls: list[dict] = []
    answer = "started"

    def __init__(self, http):
        pass

    async def start(self, **kwargs):
        type(self).calls.append(kwargs)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def starter(monkeypatch):
    _Starter.calls = []
    _Starter.answer = "started"
    monkeypatch.setattr(job, "ApiRunStarter", _Starter)
    return _Starter


def test_the_playbook_is_a_skill_the_finance_domain_has_and_the_reference_is_one_the_api_accepts():
    assert valid_playbook(job.PLAYBOOK) and valid_ref(job.close_ref(date(2026, 11, 30)))
    assert (Path("app/domains") / job.DOMAIN / "skills" / job.PLAYBOOK / "SKILL.md").is_file()


def test_the_night_closes_the_day_that_just_ended_so_a_rerun_is_the_same_event_and_tomorrow_is_a_new_one():
    assert job.close_ref(job.day_to_close(ONE_AM)) == "check-2026-11-30", "at 01:30 on the 1st the day to close is the last of the month before"
    assert job.close_ref(job.day_to_close(datetime(2026, 12, 1, 23, 59, tzinfo=UTC))) == "check-2026-11-30"
    assert job.close_ref(job.day_to_close(datetime(2026, 12, 2, 0, 0, tzinfo=UTC))) == "check-2026-12-01"
    assert job.close_ref(job.day_to_close(datetime(2027, 1, 1, 1, 0, tzinfo=UTC))) == "check-2026-12-31", "across the turn of the year"


async def test_it_asks_for_the_close_in_finance_with_the_days_reference_and_no_labels_and_no_autonomy(configured, starter, capsys):
    code = await job.run_once(dry_run=False, now=ONE_AM)

    assert code == 0
    assert starter.calls == [{"domain": "finance", "playbook": "daily-bank-check", "ref": "check-2026-11-30", "labels": (), "autonomous": False}]
    assert "check-2026-11-30 was started" in capsys.readouterr().out


async def test_an_explicit_day_closes_that_day_whatever_the_clock_says(configured, starter):
    await job.run_once(dry_run=False, day=date(2026, 10, 31), now=ONE_AM)

    assert starter.calls[0]["ref"] == "check-2026-10-31"


@pytest.mark.parametrize(
    ("answer", "code", "said"),
    [
        ("started", 0, "was started"),
        ("already_started", 0, "nothing new was started"),
        ("limit", 1, "cap on runs"),
        ("forbidden", 1, "SYSTEM_RUN_DOMAINS names finance"),
        ("rejected", 1, "skill is missing"),
        ("failed", 1, "did not answer"),
    ],
)
async def test_each_answer_of_the_api_is_a_word_and_an_exit_code_and_is_counted(configured, starter, capsys, answer, code, said):
    starter.answer = answer
    before = metric_value(metrics.agent_finance_check_runs_total, outcome=answer)

    assert await job.run_once(dry_run=False, now=ONE_AM) == code

    assert said in capsys.readouterr().out
    assert metric_value(metrics.agent_finance_check_runs_total, outcome=answer) == before + 1


async def test_a_refused_sign_in_is_one_attempt_exit_one_and_counted_and_the_password_is_not_printed(configured, starter, capsys):
    starter.answer = SignInRefusedError("credentials")
    before = metric_value(metrics.agent_finance_check_runs_total, outcome="signin_refused")

    assert await job.run_once(dry_run=False, now=ONE_AM) == 1

    out = capsys.readouterr().out
    assert "could not sign in" in out and "pw-not-printed" not in out
    assert len(starter.calls) == 1
    assert metric_value(metrics.agent_finance_check_runs_total, outcome="signin_refused") == before + 1


async def test_with_nothing_configured_it_does_nothing_and_names_the_settings_not_their_values(monkeypatch, starter, capsys):
    for name in ("mail_watch_tenant", "mail_watch_username", "mail_watch_password"):
        monkeypatch.setattr(settings, name, "")

    assert await job.run_once(dry_run=False, now=ONE_AM) == 2

    assert "MAIL_WATCH_TENANT, MAIL_WATCH_USERNAME, MAIL_WATCH_PASSWORD" in capsys.readouterr().out
    assert starter.calls == []


async def test_a_dry_run_says_what_it_would_start_and_calls_nothing(configured, starter, capsys):
    assert await job.run_once(dry_run=True, now=ONE_AM) == 0

    assert "would start the daily-bank-check playbook in finance for check-2026-11-30" in capsys.readouterr().out
    assert starter.calls == []
