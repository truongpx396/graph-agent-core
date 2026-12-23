"""What the team looks at to know the payment control is working (app/domains/finance/overview.py, `usecases.overview`, docs/TOOL_PATTERNS.md 202), over the in-memory stores.

The holds, the last run and the month's bank lines are the records and rules the agent's own tools use, so what a page says is what the agent would say, and a part with nothing behind it is
None rather than a zero."""
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.domains.finance import usecases
from app.domains.finance.ports import ledger_store
from app.domains.finance.rules.reconciliation import BankLine, Direction
from tests.domains.finance.conftest import NOW, confirm_by_phone, run
from tests.fakes.ledger import InMemoryLedgerStore

DAY = date(2026, 12, 15)


def out(i: str, who: str, amount: str, memo: str, day: date = DAY) -> BankLine:
    return BankLine(i, day, Decimal(amount), "USD", memo, who, Direction.OUT, "main", "")


async def test_a_tenant_with_nothing_recorded_has_no_holds_no_run_and_no_bank_check_not_zeros(actions, runs):
    with ledger_store.overriding(InMemoryLedgerStore()):
        got = await usecases.overview("ecorp", NOW)

    assert got.holds == () and got.last_run is None and got.bank_check is None


async def test_an_open_hold_shows_its_age_and_the_step_it_waits_at_and_moves_on_when_the_call_is_recorded(phoned, actions, runs):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-dup")

    before = await usecases.overview("ecorp", datetime.now(UTC) + timedelta(days=3, hours=1))
    await confirm_by_phone(by="maya")
    after = await usecases.overview("ecorp", datetime.now(UTC))

    bank, duplicate = before.holds
    assert (bank.invoice_id, bank.stage, bank.vendor) == ("ERP-9", "needs_call", "umbrella") and bank.age_days == 3 and "Phone the vendor" in bank.next_step
    assert (duplicate.invoice_id, duplicate.stage) == ("ERP-115", "review")
    assert [(h.invoice_id, h.stage) for h in after.holds] == [("ERP-9", "ready_to_release"), ("ERP-115", "review")] and "other than maya" in after.holds[0].next_step


async def test_a_released_hold_leaves_the_overview_and_one_tenants_holds_are_not_anothers(phoned, actions, runs):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    await confirm_by_phone(by="maya")
    await usecases.release_hold("ecorp", "sam", "ERP-9", "the vendor confirmed by phone")

    assert (await usecases.overview("ecorp", NOW)).holds == ()
    assert (await usecases.overview("other", NOW)).holds == ()


async def test_the_last_run_says_how_many_payments_it_made_in_which_currency_and_what_it_left_out_and_why(ready):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-dup")
    prepared = await run(ids=("ERP-110", "ERP-115"))

    got = await usecases.overview("ecorp", NOW)

    assert got.last_run is not None and got.last_run.id == prepared.run_id and got.last_run.prepared_by == "controller"
    assert got.last_run.payments == 1 and got.last_run.totals == {"USD": Decimal("900.00")}
    [held] = got.last_run.left_out
    assert held.invoice_id == "ERP-115" and "on hold" in held.why


async def test_a_payment_no_run_asked_for_is_the_first_thing_the_bank_check_counts_and_names(ready):
    prepared = await run()
    ref = prepared.lines[0].end_to_end_id
    await usecases.import_ledger("ecorp", {}, [], [out("T1", "ACME CORP", "900.00", f"INV-0110 {ref}"), out("T2", "UMBRELLA LOGISTICS", "927.79", "URGENT PLEASE PAY")], [])

    check = (await usecases.overview("ecorp", NOW)).bank_check

    assert check is not None and (check.first, check.last) == (DAY.replace(day=1), DAY)
    assert check.traced == 1 and check.counts["outside"] == 1 and check.money_out >= 2
    [row] = [r for r in check.lines if r.kind == "outside"]
    assert (row.who, row.amount, row.currency, row.posted) == ("UMBRELLA LOGISTICS", Decimal("927.79"), "USD", DAY)


async def test_a_long_list_is_cut_to_what_fits_but_its_count_is_the_whole(ready):
    await run()
    many = [out(f"T{n}", "UMBRELLA LOGISTICS", f"{100 + n}.00", "URGENT") for n in range(12)]
    await usecases.import_ledger("ecorp", {}, [], many, [])

    check = (await usecases.overview("ecorp", NOW)).bank_check

    assert check is not None and check.counts["outside"] == 12
    assert len([r for r in check.lines if r.kind == "outside"]) == 10
