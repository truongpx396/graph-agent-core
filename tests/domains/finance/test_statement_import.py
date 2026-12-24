"""A statement file through the use cases, over the in-memory fake: found by its content, named for the ledger, every statement in it checked before any is stored. The SQL under
`import_statement` is `tests/integration/test_finance_ledger_real_postgres.py`; the readers are `tests/domains/finance/rules/test_statement_files.py`."""
from pathlib import Path

import pytest

from app.domains.finance import usecases
from app.domains.finance.ports import StatementRefusedError
from app.domains.finance.rules.reconciliation import Direction
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    CsvOptions,
    StatementFileError,
)

FILES = Path(__file__).resolve().parents[3] / "scenarios" / "statements"
MT940 = (FILES / "ing-nl-mt940.sta").read_bytes()
CAMT = (FILES / "iso-camt053-eur.xml").read_bytes()
US = CsvOptions(fmt=CSV_PRESETS["us"], account="main", currency="USD", negative_is=Direction.OUT)


async def test_a_file_that_foots_is_stored_with_its_balances_as_the_proof(ledger):
    check, results = await usecases.import_statement_file("ecorp", "ing.sta", MT940)

    assert check.ok and [r.lines_added for r in results] == [3]
    [stored] = await ledger.statements("ecorp")
    assert (stored.account, str(stored.opening), str(stored.closing)) == ("main", "12500.00", "15717.50")


async def test_importing_the_same_file_again_adds_nothing(ledger):
    await usecases.import_statement_file("ecorp", "ing.sta", MT940)
    _, results = await usecases.import_statement_file("ecorp", "ing.sta", MT940)

    assert [(r.lines_added, r.lines_unchanged) for r in results] == [(0, 3)]


async def test_a_file_that_does_not_foot_is_sent_back_whole_and_nothing_is_stored(ledger):
    broken = MT940.replace(b"EUR15717,50", b"EUR15700,00")

    with pytest.raises(StatementRefusedError, match=r"17\.50 less"):
        await usecases.import_statement_file("ecorp", "ing.sta", broken)

    assert await ledger.statements("ecorp") == []


DECEMBER = b":940:\n:20:INGEUR261231\n:25:NL20INGB0001234567EUR\n:28C:00113/001\n:60F:C261130EUR15717,50\n:61:2612021202C100,00NTRFNONREF\n:86:/REMI/USTD//x/\n:62F:C261231EUR15817,50\n-\n"


async def test_a_file_of_two_statements_is_stored_only_when_both_foot(ledger):
    broken = DECEMBER.replace(b"EUR15817,50", b"EUR15000,00")
    with pytest.raises(StatementRefusedError, match="ending 2026-12-31"):
        await usecases.import_statement_file("ecorp", "two.sta", MT940 + broken)

    assert await ledger.statements("ecorp") == []  # the November statement foots and is still not stored: the file is the unit a person fixes


async def test_a_camt_file_is_found_by_its_content_whatever_it_is_called(ledger):
    check, _ = await usecases.import_statement_file("ecorp", "statement.txt", CAMT, {"DE89370400440532013000": "ops-eur"})

    assert [c.label for c in check.statements] == ["ops-eur"]
    [stored] = await ledger.statements("ecorp")
    assert stored.account == "ops-eur"


async def test_a_lines_id_carries_the_ledgers_label_for_any_account_but_main(ledger):
    await usecases.import_statement_file("ecorp", "a.xml", CAMT, {"DE89370400440532013000": "ops-eur"})
    check, _ = await usecases.import_statement_file("ecorp", "a.xml", CAMT, {"DE89370400440532013000": "ops-eur"})

    assert [c.lines[0].id for c in check.statements] == ["ops-eur:2026110200001"]


async def test_a_file_whose_account_the_ledger_was_not_told_to_name_is_refused(ledger):
    with pytest.raises(StatementFileError, match="name it with --account"):
        await usecases.import_statement_file("ecorp", "a.xml", CAMT, {"SOMETHING-ELSE": "main"})


async def test_a_csv_is_read_with_its_options_and_its_account_is_already_the_ledgers_label(ledger):
    csv_file = (FILES / "us-bank-with-summary.csv").read_bytes()
    check, results = await usecases.import_statement_file("ecorp", "chase.csv", csv_file, None, CsvOptions(fmt=CSV_PRESETS["us"], account="ops-usd", currency="USD", negative_is=Direction.OUT))

    assert [c.label for c in check.statements] == ["ops-usd"] and results[0].lines_added == 4


async def test_a_refusal_by_the_store_part_way_says_how_many_went_in_first(ledger):
    await usecases.import_statement_file("ecorp", "ing.sta", MT940)
    restated = MT940.replace(b":62F:C261130EUR15717,50", b":61:2611151115C10,00NTRFNONREF\n:86:/REMI/USTD//late/\n:62F:C261130EUR15727,50")
    with pytest.raises(StatementRefusedError, match=r"1 of 2 statements in the file were stored before this one"):
        await usecases.import_statement_file("ecorp", "both.sta", DECEMBER + restated)  # December is new; November is a different statement for a day already on file


async def test_a_statement_that_does_not_open_where_the_last_one_closed_is_reported_not_refused(ledger):
    await usecases.import_statement_file("ecorp", "ing.sta", MT940)
    december = (
        b":20:DEC\n:25:NL20INGB0001234567EUR\n:60F:C261130EUR99999,00\n:61:2612021202C1,00NTRFNONREF\n:86:/REMI/USTD//x/\n:62F:C261231EUR100000,00\n-\n"
    )
    check, results = await usecases.import_statement_file("ecorp", "dec.sta", december)

    assert results[0].lines_added == 1  # a first import has nothing before it, and a person decides what a gap is
    assert len(check.gaps) == 1 and "closes at 15717.50" in check.gaps[0] and "opens at 99999.00" in check.gaps[0]


async def test_a_second_account_is_not_chained_to_the_first(ledger):
    await usecases.import_statement_file("ecorp", "ing.sta", MT940)
    check, _ = await usecases.import_statement_file("ecorp", "a.xml", CAMT, {"DE89370400440532013000": "ops-eur"})

    assert check.gaps == ()


async def test_a_file_is_checked_without_a_store():
    check = usecases.check_statement_file("a.sta", MT940)

    assert check.ok and check.statements[0].statement.closing == check.statements[0].parsed.closing


async def test_a_file_of_several_accounts_needs_each_one_named(ledger):
    other = MT940.replace(b"NL20INGB0001234567EUR", b"NL20INGB0007654321EUR").replace(b"INGEUR261130", b"INGEUR261130B")
    with pytest.raises(StatementFileError, match="name it with --account"):
        usecases.check_statement_file("both.sta", MT940 + other)

    check = usecases.check_statement_file("both.sta", MT940 + other, {"NL20INGB0001234567EUR": "main", "NL20INGB0007654321EUR": "ops-eur"})
    assert [c.label for c in check.statements] == ["main", "ops-eur"] and check.ok
