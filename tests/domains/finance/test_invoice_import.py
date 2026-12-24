"""The ERP's invoices into the ledger (`import_invoice_file`, pattern 192): added once, updated when the ERP changes them, never deleted, a refusal stores nothing, and a bill that could not be read
is kept as excluded so a later reconciliation can say so. The store is the in-memory fake, so these show the use case's behaviour, not the SQL's (tests/integration covers `import_ledger`)."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.ports import LedgerFileRefusedError, ledger_store
from app.domains.finance.rules.ledger_files import InvoiceOptions, LedgerFileError
from app.domains.finance.rules.reconciliation import BankLine, Outcome
from app.domains.finance.usecases import (
    import_invoice_file,
    import_ledger,
    reconcile_period,
)
from tests.fakes.ledger import InMemoryLedgerStore

BILLS = "id,vendor,number,amount,currency\nB1,Acme Corp,INV-2026-0114,1250.00,USD\nB2,Globex LLC,INV-0200,300.00,USD\n"


@pytest.fixture
def store():
    fake = InMemoryLedgerStore()
    with ledger_store.overriding(fake):
        yield fake


async def load(text: str, **kwargs):
    return await import_invoice_file("ecorp", "bills.csv", text.encode(), **kwargs)


async def test_a_second_export_that_overlaps_the_first_adds_nothing_twice(store):
    _, first = await load(BILLS)
    _, again = await load(BILLS)

    assert (first.invoices_added, again.invoices_added, again.invoices_unchanged) == (2, 0, 2)
    assert len(await store.invoices("ecorp")) == 2


async def test_a_bill_the_erp_now_says_differently_is_updated_and_the_open_actions_on_it_are_listed(store):
    await load(BILLS)
    _, result = await load(BILLS.replace("1250.00", "1300.00"))

    assert result.invoices_changed == ("B1",)
    assert {i.id: i.amount for i in await store.invoices("ecorp")}["B1"] == Decimal("1300.00")


async def test_a_bill_left_out_of_the_next_export_stays_because_nothing_is_ever_deleted(store):
    await load(BILLS)
    await load("id,vendor,number,amount,currency\nB1,Acme Corp,INV-2026-0114,1250.00,USD\n")

    assert {i.id for i in await store.invoices("ecorp")} == {"B1", "B2"}


async def test_a_vendor_entered_twice_in_the_erp_refuses_the_file_and_stores_nothing(store):
    with pytest.raises(LedgerFileRefusedError, match="one vendor entered twice"):
        await load("id,vendor,number,amount,currency\nA,\"Acme Corp, Inc.\",1,1.00,USD\nB,ACME CORP INC,2,1.00,USD\n")

    assert await store.invoices("ecorp") == [] and await store.vendor_names("ecorp") == {}


async def test_strict_stores_nothing_from_a_file_with_a_row_it_cannot_read_and_without_it_the_row_is_kept_as_excluded(store):
    bad = BILLS + "B3,Acme Corp,INV-9,abc,USD\n"
    with pytest.raises(LedgerFileRefusedError, match="--strict"):
        await load(bad, strict=True)
    assert await store.invoices("ecorp") == []

    check, _ = await load(bad)
    assert len(check.file.invoices) == 2
    rejected = await store.rejected_rows("ecorp")
    assert [(rid, source) for rid, source, _ in rejected] == [("bills.csv#row4", "bills.csv")] and "abc" in rejected[0][2]


async def test_a_vendors_company_name_is_a_name_the_bank_may_print_and_the_vendor_is_its_own_name_too(store):
    await load(BILLS, vendors_name="v.csv", vendors_raw=b"Vendor,Company\nAcme Corp,ACME GMBH\n")

    assert (await store.vendor_names("ecorp"))["Acme Corp"] == ["Acme Corp", "ACME GMBH"]
    assert (await store.vendor_names("ecorp"))["Globex LLC"] == ["Globex LLC"]


async def test_a_file_nobody_can_read_as_invoices_raises_and_stores_nothing(store):
    with pytest.raises(LedgerFileError):
        await load("just,some,columns\n1,2,3\n")

    assert await store.invoices("ecorp") == []


async def test_a_loaded_bill_is_what_a_payment_is_matched_to(store):
    await load(BILLS)
    payment = BankLine("L1", date(2026, 11, 20), Decimal("1250.00"), "USD", "PMT ACME INV-2026-0114", "Acme Corp")
    await import_ledger("ecorp", {}, [], [payment], [])

    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 30))

    assert [(d.line_id, d.outcome, d.invoice_ids) for d in result.in_period()] == [("L1", Outcome.MATCHED, ("B1",))]


async def test_an_export_with_no_id_is_loaded_under_the_vendor_and_the_number(store):
    await load("vendor,number,amount\nAcme Corp,INV-1,10.00\n", options=InvoiceOptions(currency="USD", id_from_number=True))

    assert [i.id for i in await store.invoices("ecorp")] == ["Acme Corp/INV-1"]
