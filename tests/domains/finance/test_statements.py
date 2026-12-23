"""Statements through the use cases, over the in-memory fake. The SQL (the lock, the statement kept as the proof) is `tests/integration/test_finance_ledger_real_postgres.py`."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance import usecases
from app.domains.finance.ports import StatementRefusedError
from app.domains.finance.rules.reconciliation import BankLine, Direction
from app.domains.finance.rules.statements import Statement

NOV = Statement("main", "USD", date(2026, 11, 1), date(2026, 11, 30), Decimal("1000.00"), Decimal("850.00"))
LINES = [BankLine("S-1", date(2026, 11, 3), Decimal("100.00"), "USD", "INV-0001", "ACME CORP"), BankLine("S-2", date(2026, 11, 9), Decimal("50.00"), "USD", "INV-0002", "ACME CORP")]


async def test_a_statement_that_adds_up_is_stored_with_its_balances_as_the_proof(ledger):
    result = await usecases.import_statement("ecorp", NOV, LINES)

    assert result.lines_added == 2
    assert await ledger.statements("ecorp") == [NOV]


async def test_a_statement_that_does_not_add_up_is_refused_whole_and_nothing_is_stored(ledger):
    wrong = Statement("main", "USD", NOV.start, NOV.end, Decimal("1000.00"), Decimal("900.00"))

    with pytest.raises(StatementRefusedError, match=r"50\.00 more than the lines explain"):
        await usecases.import_statement("ecorp", wrong, LINES)

    assert await ledger.statements("ecorp") == []
    assert not any(ln.id.startswith("S-") for ln in ledger.tenants["ecorp"].lines)


async def test_a_statement_with_a_row_that_could_not_be_read_is_refused_because_it_cannot_be_checked(ledger):
    with pytest.raises(StatementRefusedError, match="1 row"):
        await usecases.import_statement("ecorp", NOV, LINES, unreadable=[("S-3", "bank_a", "amount is missing")])

    assert await ledger.statements("ecorp") == []


async def test_the_same_statement_again_adds_nothing_and_a_restated_one_is_refused(ledger):
    await usecases.import_statement("ecorp", NOV, LINES)

    again = await usecases.import_statement("ecorp", NOV, LINES)
    restated = Statement("main", "USD", NOV.start, NOV.end, Decimal("1000.00"), Decimal("849.00"))
    with pytest.raises(StatementRefusedError, match="does not restate"):
        await usecases.import_statement("ecorp", restated, [LINES[0], BankLine("S-2", date(2026, 11, 9), Decimal("51.00"), "USD", "INV-0002", "ACME CORP")])

    assert (again.lines_added, again.lines_unchanged) == (0, 2)
    assert await ledger.statements("ecorp") == [NOV]


async def test_money_in_counts_for_the_balance_and_a_second_account_is_its_own_statement(ledger):
    refund = BankLine("S-9", date(2026, 11, 4), Decimal("20.00"), "USD", "REFUND", "ACME CORP", Direction.IN)
    await usecases.import_statement("ecorp", Statement("main", "USD", NOV.start, NOV.end, Decimal("100.00"), Decimal("120.00")), [refund])
    other = BankLine("ops-usd/1", date(2026, 11, 5), Decimal("5.00"), "USD", "m", "c", Direction.OUT, "ops-usd")

    await usecases.import_statement("ecorp", Statement("ops-usd", "USD", NOV.start, NOV.end, Decimal("5.00"), Decimal("0.00")), [other])

    assert [(s.account, s.closing) for s in await ledger.statements("ecorp")] == [("main", Decimal("120.00")), ("ops-usd", Decimal("0.00"))]


async def test_the_same_statement_again_adds_nothing(ledger):
    await usecases.import_statement("ecorp", NOV, LINES)

    again = await usecases.import_statement("ecorp", NOV, LINES)

    assert (again.lines_added, again.lines_unchanged) == (0, 2)
    assert await ledger.statements("ecorp") == [NOV]
