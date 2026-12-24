"""`import_ledger` through the use case, over the in-memory fake: what a rerun, an overlapping export and a changed row do. The SQL's own behaviour (ON CONFLICT, the guard in the
same transaction) is `tests/integration/test_finance_ledger_real_postgres.py`."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.ports import ledger_store
from app.domains.finance.rules.reconciliation import BankLine, Invoice, Outcome
from app.domains.finance.usecases import import_ledger, reconcile_period
from tests.fakes.ledger import InMemoryLedgerStore

INV = Invoice("ERP-1", "acme", "INV-0001", Decimal("100.00"), "USD")
LINE = BankLine("B-1", date(2026, 11, 2), Decimal("100.00"), "USD", "INV-0001", "ACME CORP")
VENDORS = {"acme": ["Acme Corp"]}


@pytest.fixture
def store():
    fake = InMemoryLedgerStore()
    with ledger_store.overriding(fake):
        yield fake


async def test_importing_the_same_statement_twice_adds_nothing_the_second_time(store):
    first = await import_ledger("ecorp", VENDORS, [INV], [LINE], [])
    again = await import_ledger("ecorp", VENDORS, [INV], [LINE], [])

    assert (first.lines_added, first.invoices_added) == (1, 1)
    assert (again.lines_added, again.lines_unchanged, again.invoices_added, again.invoices_unchanged) == (0, 1, 0, 1)
    assert len(store.tenants["ecorp"].lines) == 1 and len(store.tenants["ecorp"].invoices) == 1


async def test_an_export_that_overlaps_the_last_one_adds_only_the_new_lines(store):
    await import_ledger("ecorp", VENDORS, [INV], [LINE], [])
    later = BankLine("B-2", date(2026, 11, 3), Decimal("55.00"), "USD", "INV-0002", "ACME CORP")

    result = await import_ledger("ecorp", VENDORS, [INV], [LINE, later], [])

    assert (result.lines_added, result.lines_unchanged) == (1, 1)


async def test_a_bank_line_that_arrives_again_with_another_amount_is_kept_as_it_was_and_reported(store):
    await import_ledger("ecorp", VENDORS, [INV], [LINE], [])
    rewritten = BankLine("B-1", date(2026, 11, 2), Decimal("1000.00"), "USD", "INV-0001", "ACME CORP")

    result = await import_ledger("ecorp", VENDORS, [INV], [rewritten], [])

    assert result.lines_conflicting == ("B-1",)
    assert store.tenants["ecorp"].lines == [LINE], "a posted line is never rewritten by a later file"


async def test_a_changed_invoice_is_updated_because_the_erp_owns_it(store):
    await import_ledger("ecorp", VENDORS, [INV], [], [])
    corrected = Invoice("ERP-1", "acme", "INV-0001", Decimal("120.00"), "USD")

    result = await import_ledger("ecorp", VENDORS, [corrected], [], [])

    assert result.invoices_changed == ("ERP-1",)
    assert store.tenants["ecorp"].invoices == [corrected]


async def test_an_import_deletes_nothing_the_file_does_not_mention(store):
    other = Invoice("ERP-2", "acme", "INV-0002", Decimal("5.00"), "USD")
    await import_ledger("ecorp", VENDORS, [INV, other], [LINE], [])

    await import_ledger("ecorp", VENDORS, [INV], [], [])

    assert {i.id for i in store.tenants["ecorp"].invoices} == {"ERP-1", "ERP-2"}
    assert [ln.id for ln in store.tenants["ecorp"].lines] == ["B-1"]


async def test_an_alias_already_stored_under_one_vendor_cannot_be_offered_under_another(store):
    await import_ledger("ecorp", VENDORS, [INV], [], [])

    with pytest.raises(ValueError, match="listed under both"):
        await import_ledger("ecorp", {"initech": ["Acme Corp"]}, [], [], [])

    assert store.tenants["ecorp"].vendors == VENDORS, "the refusal changed nothing"


async def test_a_row_that_read_badly_before_and_reads_now_is_no_longer_excluded(store):
    await import_ledger("ecorp", VENDORS, [INV], [], [("B-1", "bank_a", "amount is missing")])

    await import_ledger("ecorp", VENDORS, [INV], [LINE], [])

    assert store.tenants["ecorp"].rejected == []


async def test_an_imported_month_reconciles_the_same_as_a_replaced_one(store):
    await import_ledger("ecorp", VENDORS, [INV], [LINE], [])

    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 30))

    assert [d.outcome for d in result.decisions] == [Outcome.MATCHED]


async def test_two_tenants_import_into_their_own_ledgers(store):
    await import_ledger("ecorp", VENDORS, [INV], [LINE], [])
    await import_ledger("other", VENDORS, [], [], [])

    assert store.tenants["other"].invoices == [] and store.tenants["other"].lines == []
