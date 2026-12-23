"""The job that keeps a payment batch, tells the team and starts the screening run (scripts/jobs/finance_batch_screen.py).

Held here: a safe batch starts no run and posts an info notice, an unsafe one posts a critical notice that carries no text from the file and starts the run with the digest as the reference, the same
file twice starts nothing new, a dry run keeps and sends nothing, and each answer of the API is a word and an exit code."""
from datetime import date
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.system_runs import valid_playbook, valid_ref
from app.domains.finance import usecases
from app.domains.finance.ports import action_store, ledger_store, payment_screen_store
from app.mailbox.watch import SignInRefusedError
from app.ports.outbound.notify import team_channel
from scripts.jobs import finance_batch_screen as job
from scripts.tools.finance_load import load
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore
from tests.fakes.team_channel import RecordingTeamChannel

ACME = "DE89 3704 0044 0532 0130 00"
HEADER = "payee,iban,amount,currency,reference\n"
GOOD = HEADER + f"Acme Corp,{ACME},900.00,USD,INV-0110\n"
BAD = HEADER + f"Acme Corp,{ACME},900.00,USD,INV-0110\nSECRET PAYEE LLC,GB82 WEST 1234 5698 7654 32,10.00,USD,INV-0110\n"


@pytest.fixture
async def world(monkeypatch):
    for name, value in {"mail_watch_tenant": "ecorp", "mail_watch_username": "svc-mail", "mail_watch_password": "pw-not-printed"}.items():
        monkeypatch.setattr(settings, name, value)
    ledger, screen, channel = InMemoryLedgerStore(), InMemoryPaymentScreenStore(), RecordingTeamChannel()
    with ledger_store.overriding(ledger), payment_screen_store.overriding(screen), action_store.overriding(InMemoryActionStore()), team_channel.overriding(channel):
        await load("ecorp")
        await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 15))])
        yield screen, channel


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


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "batch.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_playbook_is_a_skill_the_finance_domain_has_and_the_reference_is_one_the_api_accepts():
    assert valid_playbook(job.PLAYBOOK) and valid_ref(job.batch_ref("3f2a9c1b04de"))
    assert (Path("app/domains") / job.DOMAIN / "skills" / job.PLAYBOOK / "SKILL.md").is_file()


async def test_a_safe_batch_is_kept_and_told_as_info_and_starts_no_run(world, starter, tmp_path, capsys):
    screen, channel = world

    assert await job.run_once(write(tmp_path, GOOD), by="maya", dry_run=False) == 0

    assert len(screen.tenants["ecorp"].batches) == 1 and starter.calls == []
    [post] = channel.posted
    assert (post["severity"], post["domain"], post["tenant"], post["channel"]) == ("info", "finance", "ecorp", "finance-payments")
    assert "safe to send, all 1 payment(s) clean" in str(post["message"]) and "submitted by maya" in str(post["message"])


async def test_an_unsafe_batch_is_told_as_critical_without_a_word_from_the_file_and_starts_the_run_with_its_digest(world, starter, tmp_path, capsys):
    screen, channel = world

    assert await job.run_once(write(tmp_path, BAD), by="maya", dry_run=False) == 1

    [batch_id] = screen.tenants["ecorp"].batches
    assert starter.calls == [{"domain": "finance", "playbook": "payment-batch-screen", "ref": f"batch-{batch_id}", "labels": (), "autonomous": False}]
    [post] = channel.posted
    message = str(post["message"])
    assert post["severity"] == "critical" and "NOT safe to send" in message and "line 2 unknown_payee" in message and f"batch-{batch_id}" in message
    assert "SECRET PAYEE" not in message and "GB82" not in message, "a notice is read in Slack: no payee, no account, no reference from the file"
    assert f"was started for batch-{batch_id}" in capsys.readouterr().out


async def test_the_same_file_again_finds_the_run_it_started_and_keeps_one_batch(world, starter, tmp_path):
    screen, _ = world
    starter.answer = "already_started"

    await job.run_once(write(tmp_path, BAD), by="maya", dry_run=False)
    await job.run_once(write(tmp_path, BAD), by="maya", dry_run=False)

    refs = [c["ref"] for c in starter.calls]
    assert len(screen.tenants["ecorp"].batches) == 1 and len(refs) == 2 and refs[0] == refs[1]


@pytest.mark.parametrize(("answer", "said"), [("limit", "cap on runs"), ("forbidden", "SYSTEM_RUN_DOMAINS names finance"), ("rejected", "skill is missing"), ("failed", "did not answer")])
async def test_each_answer_of_the_api_is_a_word_and_the_exit_code_stays_one_for_an_unsafe_batch(world, starter, tmp_path, capsys, answer, said):
    starter.answer = answer

    assert await job.run_once(write(tmp_path, BAD), by="maya", dry_run=False) == 1

    assert said in capsys.readouterr().out


async def test_a_refused_sign_in_is_one_attempt_the_team_is_still_told_and_the_password_is_not_printed(world, starter, tmp_path, capsys):
    _, channel = world
    starter.answer = SignInRefusedError("credentials")

    assert await job.run_once(write(tmp_path, BAD), by="maya", dry_run=False) == 1

    out = capsys.readouterr().out
    assert "could not sign in" in out and "pw-not-printed" not in out and len(starter.calls) == 1 and len(channel.posted) == 1


async def test_a_dry_run_screens_and_prints_but_keeps_nothing_tells_nobody_and_starts_nothing(world, starter, tmp_path, capsys):
    screen, channel = world

    assert await job.run_once(write(tmp_path, BAD), by="maya", dry_run=True) == 1

    assert screen.tenants["ecorp"].batches == {} and channel.posted == [] and starter.calls == []
    assert "Dry run: would tell the team and start the payment-batch-screen run for batch-" in capsys.readouterr().out


async def test_a_file_that_is_not_a_payment_batch_is_exit_two_and_nothing_is_kept_or_told(world, starter, tmp_path, capsys):
    screen, channel = world

    assert await job.run_once(write(tmp_path, "payee,amount\nAcme,5\n"), by="maya", dry_run=False) == 2

    assert "cannot be read as a payment batch" in capsys.readouterr().out
    assert screen.tenants["ecorp"].batches == {} and channel.posted == []


async def test_with_nothing_configured_it_does_nothing_and_names_the_settings_not_their_values(monkeypatch, world, starter, tmp_path, capsys):
    for name in ("mail_watch_tenant", "mail_watch_username", "mail_watch_password"):
        monkeypatch.setattr(settings, name, "")

    assert await job.run_once(write(tmp_path, GOOD), by="maya", dry_run=False) == 2

    assert "MAIL_WATCH_TENANT, MAIL_WATCH_USERNAME, MAIL_WATCH_PASSWORD" in capsys.readouterr().out
    assert starter.calls == []
