"""`make finance-invoices`: the exit code is the contract (0 read, 1 refused, 2 unreadable), `--check` needs no database, and nothing the ERP wrote is printed but counts and reasons."""
from pathlib import Path

import pytest

from app.domains.finance.ports import ledger_store
from scripts.tools.finance_invoices import parser, run
from tests.fakes.ledger import InMemoryLedgerStore

FILES = Path(__file__).resolve().parents[3] / "scenarios" / "ledger"


@pytest.fixture
def ledger():
    with ledger_store.overriding(InMemoryLedgerStore()) as fake:
        yield fake


async def run_cli(*argv: str) -> int:
    return await run(parser().parse_args(list(argv)))


async def test_check_describes_the_file_exits_zero_and_stores_nothing(ledger, capsys):
    assert await run_cli("--check", "--invoices", str(FILES / "bills-us.csv"), "--format", "us", "--currency", "USD") == 0
    out = capsys.readouterr().out

    assert "bills-us.csv: 4 invoice(s), 1 credit note(s), 2 vendor(s), 1 row(s) not read, 3 left out" in out
    assert "invoices add up to 15880.50 USD (credit notes not taken off): compare with the ERP's own report" in out
    assert "could not read row 12" in out and "left out row 9" in out
    assert await ledger.invoices("ecorp") == []


async def test_nothing_the_erp_wrote_is_printed_but_counts_and_reasons(ledger, capsys):
    await run_cli("--check", "--invoices", str(FILES / "bills-us.csv"), "--vendors", str(FILES / "vendors-list.csv"), "--format", "us", "--currency", "USD")

    assert not any(word in capsys.readouterr().out for word in ("Acme", "Globex", "ACME GMBH", "INV-2026"))


async def test_a_load_stores_the_bills_and_says_what_was_added(ledger, capsys):
    code = await run_cli("--tenant", "ecorp", "--invoices", str(FILES / "bills-us.csv"), "--format", "us", "--currency", "USD")

    assert code == 0 and "stored: 5 invoice(s) added, 0 already there, 0 changed" in capsys.readouterr().out
    assert len(await ledger.invoices("ecorp")) == 5


async def test_a_file_with_an_unreadable_row_under_strict_exits_one_and_stores_nothing(ledger, capsys):
    code = await run_cli("--tenant", "ecorp", "--strict", "--invoices", str(FILES / "bills-us.csv"), "--format", "us", "--currency", "USD")

    assert code == 1 and "refused, nothing stored" in capsys.readouterr().out
    assert await ledger.invoices("ecorp") == []


async def test_a_file_that_is_not_a_list_of_invoices_exits_two(ledger, tmp_path, capsys):
    path = tmp_path / "other.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")

    assert await run_cli("--check", "--invoices", str(path)) == 2
    assert "cannot be read as a list of invoices" in capsys.readouterr().out


async def test_an_oracle_style_file_needs_its_ids_said(ledger, capsys):
    path = str(FILES / "bills-oracle-lines.csv")

    assert await run_cli("--check", "--invoices", path, "--format", "uk") == 2
    assert "--id-from-number" in capsys.readouterr().out
    assert await run_cli("--check", "--invoices", path, "--format", "uk", "--id-from-number") == 0
    assert "2 invoice(s), 1 credit note(s)" in capsys.readouterr().out
