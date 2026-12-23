"""`make finance-statement`: the exit code is the contract (0 foots, 1 does not, 2 unreadable), and nothing a bank wrote is printed."""
from pathlib import Path

import pytest

from app.domains.finance.ports import ledger_store
from scripts.tools.finance_statement import accounts_from, parser, run
from tests.fakes.ledger import InMemoryLedgerStore

FILES = Path(__file__).resolve().parents[3] / "scenarios" / "statements"


@pytest.fixture
def ledger():
    with ledger_store.overriding(InMemoryLedgerStore()) as fake:
        yield fake


async def run_cli(*argv: str) -> int:
    return await run(parser().parse_args(list(argv)))


async def test_a_file_that_foots_exits_zero_and_says_so(capsys):
    assert await run_cli("--check", str(FILES / "iso-camt053-eur.xml")) == 0
    out = capsys.readouterr().out
    assert "iso-camt053-eur.xml: main (4 lines, 2026-11-01 to 2026-11-30, 20000.00 to 20735.00 EUR): foots" in out


async def test_nothing_a_bank_wrote_is_printed(capsys):
    await run_cli("--check", str(FILES / "iso-camt053-eur.xml"), str(FILES / "ing-nl-mt940.sta"))
    out = capsys.readouterr().out
    assert not any(word in out for word in ("ACME", "GLOBEX", "UMBRELLA", "INV-", "NL02ABNA"))


async def test_a_statement_that_does_not_foot_exits_one_with_how_far_off(tmp_path, capsys):
    broken = tmp_path / "broken.sta"
    broken.write_bytes((FILES / "ing-nl-mt940.sta").read_bytes().replace(b"EUR15717,50", b"EUR15700,00"))

    assert await run_cli("--check", str(broken)) == 1
    assert "DOES NOT FOOT" in capsys.readouterr().out


async def test_a_file_that_is_not_a_statement_exits_two(tmp_path, capsys):
    junk = tmp_path / "junk.txt"
    junk.write_bytes(b"hello")

    assert await run_cli("--check", str(junk)) == 2
    assert "cannot be read as a statement" in capsys.readouterr().out


async def test_a_csv_is_read_once_it_is_told_what_it_is(capsys):
    csv_file = str(FILES / "us-bank-newest-first.csv")
    assert await run_cli("--check", csv_file) == 2  # a CSV does not describe itself
    assert await run_cli("--check", "--format", "us", "--currency", "usd", "--negative", "out", csv_file) == 0
    assert "main (4 lines, 2026-11-02 to 2026-11-30" in capsys.readouterr().out


async def test_a_signed_amount_column_is_never_read_without_being_told_the_sign(capsys):
    assert await run_cli("--check", "--format", "us", "--currency", "USD", str(FILES / "us-bank-newest-first.csv")) == 2
    assert "negative amount is money out or money in" in capsys.readouterr().out


async def test_the_file_is_stored_without_check_and_a_second_run_adds_nothing(ledger, capsys):
    path = str(FILES / "ing-nl-mt940.sta")
    assert await run_cli("--tenant", "ecorp", path) == 0
    assert "stored: 3 lines added, 0 already there" in capsys.readouterr().out
    assert await run_cli("--tenant", "ecorp", path) == 0
    assert "stored: 0 lines added, 3 already there" in capsys.readouterr().out


def test_an_account_option_must_say_which_account_it_names():
    assert accounts_from(["NL20=main", " DE89 = ops-eur "]) == {"NL20": "main", "DE89": "ops-eur"}
    with pytest.raises(SystemExit, match="IBAN=label"):
        accounts_from(["no-equals-sign"])
