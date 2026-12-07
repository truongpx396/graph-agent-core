"""The Monday job that starts the weekly mailbox review (scripts/jobs/mail_weekly_review.py, specs/033 "Scenario B").

Held here: the run is asked for in the ops domain with a playbook the ops domain really has and a reference the API accepts, the reference is the ISO week (so a rerun the same week
starts nothing and the next Monday starts one), no autonomy and no labels are asked for, a refused sign-in is one attempt and exit 1, and each answer of the API becomes the word and the
exit code a cron job's owner sees. The HTTP starter itself is `test_mail_watch.py`'s."""
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core import metrics
from app.core.system_runs import valid_playbook, valid_ref
from app.mailbox.watch import SignInRefusedError
from scripts.jobs import mail_weekly_review
from tests.conftest import metric_value

MONDAY = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


@pytest.fixture
def configured(monkeypatch):
    for name, value in {"mail_watch_tenant": "acme", "mail_watch_username": "svc-mail", "mail_watch_password": "pw-not-printed"}.items():
        monkeypatch.setattr(mail_weekly_review.settings, name, value)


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
    monkeypatch.setattr(mail_weekly_review, "ApiRunStarter", _Starter)
    return _Starter


def test_the_playbook_is_a_skill_the_ops_domain_has_and_the_reference_is_one_the_api_accepts():
    assert valid_playbook(mail_weekly_review.PLAYBOOK) and valid_ref(mail_weekly_review.week_ref(MONDAY))
    assert (Path("app/domains") / mail_weekly_review.DOMAIN / "skills" / mail_weekly_review.PLAYBOOK / "SKILL.md").is_file()


def test_the_reference_is_the_iso_week_so_a_rerun_the_same_week_is_the_same_event_and_next_monday_is_a_new_one():
    assert mail_weekly_review.week_ref(MONDAY) == "2026-W50"
    assert mail_weekly_review.week_ref(datetime(2026, 12, 13, 23, 59, tzinfo=UTC)) == "2026-W50", "Sunday night is still that week"
    assert mail_weekly_review.week_ref(datetime(2026, 12, 14, 0, 0, tzinfo=UTC)) == "2026-W51"
    assert mail_weekly_review.week_ref(datetime(2027, 1, 1, 9, 0, tzinfo=UTC)) == "2026-W53", "the ISO year, not the calendar year, at the turn of the year"


async def test_it_asks_for_the_review_in_ops_with_the_weeks_reference_and_no_labels_and_no_autonomy(configured, starter, capsys):
    code = await mail_weekly_review.run_once(dry_run=False, now=MONDAY)

    assert code == 0
    assert starter.calls == [{"domain": "ops", "playbook": "mail-weekly-review", "ref": "2026-W50", "labels": (), "autonomous": False}]
    assert "2026-W50 was started" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "code", "said"),
    [
        ("started", 0, "was started"),
        ("already_started", 0, "nothing new was started"),
        ("limit", 1, "cap on runs"),
        ("forbidden", 1, "SYSTEM_RUN_ROLES"),
        ("rejected", 1, "skill is missing"),
        ("failed", 1, "did not answer"),
    ],
)
async def test_each_answer_of_the_api_is_a_word_and_an_exit_code_and_is_counted(configured, starter, capsys, answer, code, said):
    starter.answer = answer
    before = metric_value(metrics.agent_mail_review_runs_total, outcome=answer)

    assert await mail_weekly_review.run_once(dry_run=False, now=MONDAY) == code

    assert said in capsys.readouterr().out
    assert metric_value(metrics.agent_mail_review_runs_total, outcome=answer) == before + 1


async def test_a_refused_sign_in_is_one_attempt_exit_one_and_counted_and_the_password_is_not_printed(configured, starter, capsys):
    starter.answer = SignInRefusedError("credentials")
    before = metric_value(metrics.agent_mail_review_runs_total, outcome="signin_refused")

    assert await mail_weekly_review.run_once(dry_run=False, now=MONDAY) == 1

    out = capsys.readouterr().out
    assert "could not sign in" in out and "pw-not-printed" not in out
    assert len(starter.calls) == 1
    assert metric_value(metrics.agent_mail_review_runs_total, outcome="signin_refused") == before + 1


async def test_with_nothing_configured_it_does_nothing_and_names_the_settings_not_their_values(monkeypatch, starter, capsys):
    for name in ("mail_watch_tenant", "mail_watch_username", "mail_watch_password"):
        monkeypatch.setattr(mail_weekly_review.settings, name, "")

    assert await mail_weekly_review.run_once(dry_run=False, now=MONDAY) == 2

    assert "MAIL_WATCH_TENANT, MAIL_WATCH_USERNAME, MAIL_WATCH_PASSWORD" in capsys.readouterr().out
    assert starter.calls == []


async def test_a_dry_run_says_what_it_would_start_and_calls_nothing(configured, starter, capsys):
    assert await mail_weekly_review.run_once(dry_run=True, now=MONDAY) == 0

    assert "would start the mail-weekly-review playbook in ops for 2026-W50" in capsys.readouterr().out
    assert starter.calls == []
