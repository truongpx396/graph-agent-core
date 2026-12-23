"""The use cases over the ledger port: a period is decided with the lines before it, balances follow the decisions, and a load refuses a clashing vendor table."""
from datetime import date
from decimal import Decimal

import pytest

from app.domains.finance.ports import ledger_store
from app.domains.finance.rules.reconciliation import Outcome
from app.domains.finance.usecases import (
    amount_by_currency,
    invoice_balances,
    load_ledger,
    reconcile_period,
)
from tests.fakes.ledger import InMemoryLedgerStore


async def test_a_period_is_decided_with_the_lines_before_it(ledger):
    # Invoice 105 was paid on 21 and again on 23 November, invoice 117 on 20 and again on 23, and the two invoices 305 and 306 on 21 and again on 23. A period that starts on the 23rd still sees all three second payments as duplicates.
    result = await reconcile_period("ecorp", date(2026, 11, 23), date(2026, 11, 23))

    assert [d.outcome for d in result.decisions].count(Outcome.DUPLICATE) == 3
    assert all(result.lines[d.line_id].posted == date(2026, 11, 23) for d in result.decisions)


async def test_lines_after_the_period_do_not_exist_for_it(ledger):
    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 20))

    assert max(ln.posted for ln in result.lines.values()) <= date(2026, 11, 20)
    assert Outcome.DUPLICATE not in {d.outcome for d in result.decisions}  # the second payment is on the 23rd


async def test_another_tenant_sees_nothing(ledger):
    result = await reconcile_period("someone-else", date(2026, 11, 1), date(2026, 11, 30))

    assert result.decisions == () and result.invoices == () and result.rejected == ()


async def test_amounts_are_added_per_currency_by_code(ledger):
    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 30))

    unplaced = result.in_period(Outcome.UNMATCHED) + result.in_period(Outcome.DUPLICATE)
    # worked by hand from the planted lines: 750.00 + 310.15 + 990.00 + 640.00 + 1,300.00 (two open invoices of initech together) + 2,650.00 (the second payment of 117) + 1,000.00 (the second payment of 305 and 306) = 7,640.15 USD; 3,210.00 (the second payment of 105) + 2,900.00 (100.00 short of 301 and 302) = 6,110.00 EUR; the yen batch now settles invoices 106 and 107, so no JPY is left
    assert amount_by_currency(result, unplaced) == {"EUR": Decimal("6110.00"), "USD": Decimal("7640.15")}


async def test_balances_follow_the_decisions(ledger):
    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 30))
    balances = invoice_balances(result)

    assert balances["ERP-104"] == ("settled", Decimal(0))  # 3,000 then 2,000 of 5,000
    assert balances["ERP-102"] == ("partial", Decimal("40.00"))  # paid 2% short: a discount hint, never a settlement
    ninth = next(i for i in result.invoices if i.id == "ERP-9")
    assert balances["ERP-9"] == ("open", ninth.amount)  # nobody paid every ninth invoice


async def test_a_partial_payment_leaves_the_rest_owed(ledger):
    result = await reconcile_period("ecorp", date(2026, 11, 1), date(2026, 11, 22))  # before the second 2,000 arrives on the 25th

    assert invoice_balances(result)["ERP-104"] == ("partial", Decimal("2000.00"))


async def test_a_load_replaces_the_whole_ledger_and_a_rerun_converges(ledger):
    first = await ledger.invoices("ecorp")
    await load_ledger("ecorp", await ledger.vendor_names("ecorp"), first, await ledger.bank_lines("ecorp", date(2026, 12, 31)), await ledger.rejected_rows("ecorp"))

    assert await ledger.invoices("ecorp") == first


async def test_a_vendor_name_listed_under_two_vendors_is_refused_before_anything_is_written():
    fake = InMemoryLedgerStore()
    with ledger_store.overriding(fake), pytest.raises(ValueError, match="both"):
        await load_ledger("ecorp", {"a": ["Acme Corp"], "b": ["ACME CORPORATION"]}, [], [], [])

    assert fake.tenants == {}
