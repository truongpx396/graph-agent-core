"""The screen CLI (scripts/tools/finance_screen.py): `check` writes nothing and its exit code is the gate for a payment run; `accounts` is a person's."""
from datetime import date
from pathlib import Path

import pytest

from app.domains.finance import usecases
from app.domains.finance.ports import action_store, ledger_store, payment_screen_store
from scripts.tools import finance_screen as cli
from scripts.tools.finance_load import load
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore

ACME = "DE89 3704 0044 0532 0130 00"
NEW = "GB82 WEST 1234 5698 7654 32"
HEADER = "payee,iban,amount,currency,reference\n"


@pytest.fixture
async def world():
    screen = InMemoryPaymentScreenStore()
    with ledger_store.overriding(InMemoryLedgerStore()), payment_screen_store.overriding(screen), action_store.overriding(InMemoryActionStore()):
        await load("ecorp")
        await usecases.import_vendor_accounts("ecorp", [("acme", ACME, date(2026, 10, 15))])
        yield screen


def write(tmp_path: Path, text: str, name="batch.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


async def test_a_safe_batch_exits_zero_and_a_batch_with_a_flagged_line_exits_one_and_neither_writes(world, tmp_path, capsys):
    before = (dict(world.tenants["ecorp"].accounts), dict(world.tenants["ecorp"].batches))

    assert await cli.check("ecorp", write(tmp_path, HEADER + f"Acme Corp,{ACME},900.00,USD,INV-0110\n"), flagged=False) == 0
    assert "SAFE TO SEND" in capsys.readouterr().out
    assert await cli.check("ecorp", write(tmp_path, HEADER + f"Acme Corp,{NEW},900.00,USD,INV-0110\n"), flagged=False) == 1
    out = capsys.readouterr().out
    assert "NOT SAFE TO SEND" in out and "account_changed" in out

    assert (dict(world.tenants["ecorp"].accounts), dict(world.tenants["ecorp"].batches)) == before


async def test_flagged_prints_only_the_payments_that_need_a_person(world, tmp_path, capsys):
    await cli.check("ecorp", write(tmp_path, HEADER + f"Acme Corp,{ACME},900.00,USD,INV-0110\nNobody Ltd,{ACME},1.00,USD,INV-0110\n"), flagged=True)

    out = capsys.readouterr().out
    assert "Nobody Ltd" in out and "900.00" not in out


async def test_a_file_that_cannot_be_read_as_a_batch_exits_two(world, tmp_path, capsys):
    assert await cli.check("ecorp", write(tmp_path, "payee,amount\nAcme,5\n"), flagged=False) == 2
    assert "cannot be read as a payment batch" in capsys.readouterr().out


async def test_a_pain001_file_is_screened_the_same_way(world, tmp_path, capsys):
    xml = f"""<Document><CstmrCdtTrfInitn><PmtInf><CdtTrfTxInf><Amt><InstdAmt Ccy="USD">900.00</InstdAmt></Amt><Cdtr><Nm>Acme Corp</Nm></Cdtr>
    <CdtrAcct><Id><IBAN>{ACME.replace(' ', '')}</IBAN></Id></CdtrAcct><RmtInf><Ustrd>INV-0110</Ustrd></RmtInf></CdtTrfTxInf></PmtInf></CstmrCdtTrfInitn></Document>"""

    assert await cli.check("ecorp", write(tmp_path, xml, "batch.xml"), flagged=False) == 0


async def test_accounts_import_refuses_a_vendor_the_books_do_not_have_and_exits_one(world, tmp_path, capsys):
    import argparse

    history = write(tmp_path, f"vendor,account,last_paid\nglobex,{NEW},2026-10-01\nnobody,{NEW},\n", "history.csv")

    code = await cli.accounts(argparse.Namespace(action="import", tenant="ecorp", file=history))

    assert code == 1 and "1 account(s) added; refused: nobody: not a vendor in the books" in capsys.readouterr().out


async def test_accounts_verify_then_check_turns_a_blocked_account_clean(world, tmp_path, capsys):
    import argparse

    changed = write(tmp_path, HEADER + f"Acme Corp,{NEW},900.00,USD,INV-0110\n")
    assert await cli.check("ecorp", changed, flagged=False) == 1

    verify = argparse.Namespace(action="verify", tenant="ecorp", vendor="acme", account=NEW, by="controller", on="2026-11-28")
    assert await cli.accounts(verify) == 0
    assert await cli.check("ecorp", changed, flagged=False) == 0


async def test_accounts_paid_refuses_a_batch_that_is_not_safe_and_records_nothing(world, tmp_path, capsys):
    import argparse

    bad = write(tmp_path, HEADER + f"Acme Corp,{NEW},900.00,USD,INV-0110\n")

    code = await cli.accounts(argparse.Namespace(action="paid", tenant="ecorp", file=bad, on="2026-12-01"))

    assert code == 1 and "not safe" in capsys.readouterr().out
    assert [a.account for a in (await world.known_accounts("ecorp"))["acme"]] == ["DE89370400440532013000"]
