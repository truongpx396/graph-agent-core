"""The demo, end to end, with no model (docs/DEMO.md): the logic every step of the story depends on, run through the real use cases over the in-memory stores.

What a model does in the demo (reads the email, sends the investigators out, explains) is not here and has not been rehearsed. What is here is everything that must be true under it: the files load, a forged
"new bank details" email holds PayStream's invoices, a payment run leaves them out, a vendor who says it did not ask keeps the hold in place, a payment someone makes by hand anyway is found on the next
statement, and the numbers on screen are the ones this prints."""
import re
from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.rules.ledger_files import InvoiceOptions
from app.domains.finance.rules.reconciliation import find_duplicate_invoices
from app.domains.finance.rules.statement_files import CSV_PRESETS
from scripts.tools import finance_demo as demo
from tests.domains.finance.conftest import confirm_by_phone

EMAIL_AT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
FIRST_LOAD = datetime(2026, 9, 1, tzinfo=UTC)
RUN_DAY = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
T = "ecorp"


@pytest.fixture
async def story(actions, callbacks, screen_store, runs, outbox, mailbox, monkeypatch):
    """The demo client's books: vendors with phones, five bills, the accounts they were last paid on, a paying account, and the forged email."""
    from app.domains.finance.ports import ledger_store
    from tests.fakes.ledger import InMemoryLedgerStore

    monkeypatch.setattr(settings, "finance_payer_name", "Orbitly")
    monkeypatch.setattr(settings, "finance_payer_accounts", f"EUR={demo.ACCOUNT_IBAN}")
    monkeypatch.setattr(settings, "finance_drop_prefix", "finance-drop")
    mailbox.seed(T, "VB-1", category="vendor_bank_change", sender="dana.okafor@paystream.example", received_at=EMAIL_AT)
    with ledger_store.overriding(InMemoryLedgerStore()):
        await usecases.import_vendor_contacts(T, "vendors.csv", demo.vendors_csv().encode(), FIRST_LOAD)  # the phones, on file since the first load, long before the email
        await usecases.import_vendor_file(T, "vendors.csv", demo.vendors_csv().encode())  # the names (and the same phones again: nothing new)
        await usecases.import_invoice_file(T, "bills.csv", demo.bills_csv().encode(), options=InvoiceOptions(fmt=CSV_PRESETS["de"], currency="EUR"))
        await usecases.import_vendor_accounts(T, demo.accounts())
        yield


async def hold_paystream() -> list[str]:
    """What the bank-change playbook does for every unpaid PayStream invoice: a hold that names the email."""
    held = []
    for n, invoice in enumerate(("B-5001", "B-5002", "B-5003"), start=1):
        out = await usecases.hold_payment(T, "finance-run", invoice, "bank_details_changed", f"hold-{n}", "VB-1")
        assert out.status == "recorded", out.why
        held.append(invoice)
    return held


async def test_the_files_load_into_the_books_the_way_the_demo_says(story):
    from app.domains.finance.ports import callback_store, ledger_store

    invoices = await ledger_store.get().invoices(T)
    contacts = await callback_store.get().contacts(T, "PayStream")

    assert sorted(i.id for i in invoices) == ["B-3302", "B-4410", "B-5001", "B-5002", "B-5003", "B-7710"], "the voided bill and the total line of the export are not in the books"
    assert [i.id for i in invoices if not i.number] == ["B-4410"], "one bill came with no number, and is kept, said, and not in the run the demo asks for (it is due after it)"
    assert {c.value for c in contacts if c.kind == "phone"} == {"+442079460100"} and all(c.baseline for c in contacts)
    assert [(g[0].id, g[1].id) for g in find_duplicate_invoices(invoices)] == [("B-5001", "B-5003")], "PayStream's first bill was entered twice (`INV-5001` and `5001`)"


async def test_once_a_statement_is_in_the_duplicates_tool_names_the_bill_entered_twice_whatever_way_its_number_is_written(story, outbox):
    """The live script's data problem is `INV-5001` and `5001`: one bill written two ways. The tool says so from the first statement on; before one, no period exists and it says that (pattern 187)."""
    from app.domains.finance.tools import find_duplicate_payments
    from tests.domains.finance.conftest import CONFIG

    before = await find_duplicate_payments.ainvoke({}, config=CONFIG)
    await hold_paystream()
    prepared = await usecases.prepare_run(T, "controller", [], date(2026, 12, 15), now=RUN_DAY)
    await usecases.import_statement_file(T, "dec15.sta", demo.bank_statement(demo.payments_of_run(outbox.objects[prepared.file_key]), day=date(2026, 12, 15)).encode())

    out = await find_duplicate_payments.ainvoke({"start": "2026-12-01", "end": "2026-12-15"}, config=CONFIG)

    assert before == "The ledger holds no bank lines for this tenant yet, so there is no period to report on."
    assert "Invoices entered twice in the ERP (whole ledger, not only the period): 1." in out
    assert "INV-5001 (B-5001), 5001 (B-5003): PayStream, 1,240.00 EUR" in out, out


async def test_the_forged_email_holds_paystreams_invoices_and_the_run_leaves_them_out_while_paying_the_others(story):
    held = await hold_paystream()

    out = await usecases.prepare_run(T, "controller", [], date(2026, 12, 15), now=RUN_DAY)

    assert out.status == "prepared" and sorted(ln.invoice_id for ln in out.lines) == ["B-3302", "B-7710"]
    assert {x.invoice_id for x in out.left_out} == set(held), "all three held invoices are left out, each for its own reason"
    assert all("on hold" in x.why and "bank_details_changed" in x.why for x in out.left_out)
    assert {k: str(v) for k, v in out.totals.items()} == {"EUR": "2720.00"}


async def test_a_vendor_who_says_it_did_not_ask_keeps_the_hold_and_nobody_can_lift_it_alone(story):
    await hold_paystream()

    none_yet = await usecases.release_hold(T, "sam", "B-5001", "looks fine")
    await confirm_by_phone("maya", "VB-1", "+44 20 7946 0100", confirmed=False)
    refused = await usecases.release_hold(T, "sam", "B-5001", "looks fine")
    wrong_number = await confirm_by_phone("maya", "VB-1", "+44 7700 900123")

    assert none_yet.status == "refused" and "record_callback" in none_yet.why
    assert refused.status == "refused" and "did not ask for this change" in refused.why
    assert wrong_number.status == "refused" and "not one the vendor has on file" in wrong_number.why
    assert await usecases.held_invoice_ids(T) == {"B-5001", "B-5002", "B-5003"}


async def test_the_other_branch_a_confirmed_call_by_one_person_lets_another_lift_a_hold_and_the_next_run_pays_it(story):
    await hold_paystream()
    await confirm_by_phone("maya", "VB-1", "+44 20 7946 0100", confirmed=True)

    by_the_same = await usecases.release_hold(T, "maya", "B-5002", "confirmed by phone")
    released = await usecases.release_hold(T, "sam", "B-5002", "confirmed by phone")
    again = await usecases.prepare_run(T, "controller", ["B-5002"], None, now=RUN_DAY)

    assert by_the_same.status == "refused" and "second person" in by_the_same.why and released.status == "released"
    assert again.status == "prepared" and [ln.invoice_id for ln in again.lines] == ["B-5002"]


async def test_a_payment_made_by_hand_anyway_is_found_on_the_next_statement_and_the_runs_own_payments_are_traced(story, outbox):
    await hold_paystream()
    prepared = await usecases.prepare_run(T, "controller", [], date(2026, 12, 15), now=RUN_DAY)
    statement = demo.bank_statement(demo.payments_of_run(outbox.objects[prepared.file_key]) + demo.parse_outside(["PayStream=1240.00=URGENT"]), day=date(2026, 12, 15))

    checked, results = await usecases.import_statement_file(T, "dec15.sta", statement.encode())
    got = await usecases.trace_period(T, date(2026, 12, 15), date(2026, 12, 15))

    assert checked.ok and results[0].lines_added == 3
    assert sorted(t.payment.line.invoice_id for t in got.trace.traced) == ["B-3302", "B-7710"] and {t.how for t in got.trace.traced} == {"reference"}
    assert got.trace.account_unchecked == 0 and got.trace.redirected == [], "the made-up bank prints each payee's account, so the run's payments are checked to the account and not only to the name"
    assert [(ln.counterparty, str(ln.amount)) for ln in got.trace.outside] == [("PAYSTREAM", "1240.00")], "the hold stopped the run, and someone paid PayStream by hand: this is the line the control exists to find, under the capitals a bank prints"
    assert got.trace.problems == 1 and got.money_out == 3


async def test_a_run_payment_the_bank_sent_to_another_account_is_found_even_though_the_name_and_the_amount_are_right(story, outbox):
    await hold_paystream()
    prepared = await usecases.prepare_run(T, "controller", [], date(2026, 12, 15), now=RUN_DAY)
    payments = demo.redirect(demo.payments_of_run(outbox.objects[prepared.file_key]), ["Marlowe Print=NL91ABNA0417164300"])

    checked, _ = await usecases.import_statement_file(T, "dec15.sta", demo.bank_statement(payments, day=date(2026, 12, 15)).encode())
    got = await usecases.trace_period(T, date(2026, 12, 15), date(2026, 12, 15))

    assert checked.ok
    assert [(t.payment.line.invoice_id, t.bank.counterparty_account) for t in got.trace.redirected] == [("B-7710", "NL91ABNA0417164300")]
    assert [t.payment.line.invoice_id for t in got.trace.traced] == ["B-3302"] and got.trace.problems == 1


async def test_the_one_statement_the_demo_drops_carries_both_findings_and_the_run_still_traces_its_clean_payment(story, outbox):
    """`make finance-demo-statement` (steps 5 and 5b): a payment made by hand and a run payment sent elsewhere, on one statement, because the books refuse a second one for the same day."""
    await hold_paystream()
    prepared = await usecases.prepare_run(T, "controller", [], date(2026, 12, 15), now=RUN_DAY)
    payments = demo.redirect(demo.payments_of_run(outbox.objects[prepared.file_key]), [demo.REDIRECTED_PAYMENT]) + demo.parse_outside([demo.OUTSIDE_PAYMENT])

    checked, _ = await usecases.import_statement_file(T, "dec15.sta", demo.bank_statement(payments, day=date(2026, 12, 15)).encode())
    got = await usecases.trace_period(T, date(2026, 12, 15), date(2026, 12, 15))

    assert checked.ok and got.money_out == 3
    assert [t.payment.line.invoice_id for t in got.trace.traced] == ["B-3302"]
    assert [(t.payment.line.invoice_id, t.bank.counterparty_account) for t in got.trace.redirected] == [("B-7710", "NL91ABNA0417164300")]
    assert [(ln.counterparty, str(ln.amount)) for ln in got.trace.outside] == [("PAYSTREAM", "1240.00")]
    assert [ln.id for ln in got.trace.outside] == ["20261215-0003"] and [t.bank.id for t in got.trace.redirected] == ["20261215-0002"], "the line ids docs/DEMO.md shows"
    assert got.trace.problems == 2


async def test_a_phone_swapped_before_the_forged_email_is_told_with_the_hold_and_only_the_number_from_before_can_be_called(story):
    """Demo step 1b: `vendors-moved.csv` is dropped, then the email arrives. The new number is PayStream's own reply line as far as the books can tell; it is the first step of the fraud."""
    moved = await usecases.import_vendor_contacts(T, "vendors-moved.csv", demo.vendors_csv(moved=True).encode(), EMAIL_AT - timedelta(hours=1))
    assert moved.changed == (("PayStream", "phone"),)

    out = await usecases.hold_payment(T, "finance-run", "B-5001", "bank_details_changed", "hold-1", "VB-1")

    assert out.status == "recorded" and "CONTACT CHANGED BEFORE THIS BANK CHANGE: phone +442079460999" in out.sequence
    to_the_new = await confirm_by_phone(phone="+44 20 7946 0999")
    to_the_old = await confirm_by_phone(phone="+44 20 7946 0100", call="tc-2")
    assert to_the_new.status == "refused" and "too new" in to_the_new.why, "an hour old: the age rule already refuses it; the swap rule is what refuses one that waited (test_callback.py)"
    assert to_the_old.status == "recorded"


# --- how the model names things (found walking the script on the hosted model) --------------------------------------------------------------------------------


async def test_a_hold_named_by_the_number_the_row_printed_is_recorded_on_the_ledgers_id_and_not_refused_after_a_person_approved_it(story, actions):
    """The rows read `INV-5001 (B-5001)`. The model passed `INV-5001`, the approver approved, and the tool said "There is no invoice INV-5001": a second approval, for nothing."""
    outs = [await usecases.hold_payment(T, "finance-run", ref, "bank_details_changed", f"hold-{n}", "VB-1") for n, ref in enumerate(("INV-5001", "INV-5002", "5001"), start=1)]

    assert [o.status for o in outs] == ["recorded"] * 3, [o.why for o in outs]
    assert sorted(row.invoice_id for _, row, _, _ in actions.rows) == ["B-5001", "B-5002", "B-5003"], "the number 5001 is B-5003's own, written the other way from B-5001's"
    assert [o.invoice.id for o in outs if o.invoice] == ["B-5001", "B-5002", "B-5003"]


async def test_the_hold_is_the_same_hold_whichever_way_it_was_named_so_the_second_approval_round_records_nothing_new(story, actions):
    first = await usecases.hold_payment(T, "finance-run", "INV-5001", "bank_details_changed", "hold-1", "VB-1")
    again = await usecases.hold_payment(T, "finance-run", "B-5001", "bank_details_changed", "hold-2", "VB-1")

    assert first.status == "recorded" and again.status == "already_recorded" and len(actions.rows) == 1


async def test_a_reference_that_names_no_invoice_is_refused_with_how_an_id_looks_and_records_nothing(story, actions):
    out = await usecases.hold_payment(T, "finance-run", "INV-9999", "bank_details_changed", "hold-1", "VB-1")

    assert out.status == "refused" and "no invoice INV-9999" in out.why and "like B-5001" in out.why and actions.rows == []


async def test_a_hold_is_released_and_its_evidence_read_by_the_number_as_well(story, actions):
    await usecases.hold_payment(T, "finance-run", "5001", "likely_duplicate", "hold-1")

    evidence = await usecases.hold_evidence(T, "5001", "text", RUN_DAY)
    released = await usecases.release_hold(T, "maya", "5001", "it is a copy a person checked: the vendor sent two")

    assert evidence is not None and "B-5003" in evidence
    assert released.status == "released" and released.invoice_id == "B-5003"


async def test_a_run_asked_for_by_the_invoices_numbers_pays_those_invoices(story, outbox):
    out = await usecases.prepare_run(T, "controller", ["INV-7710", "B-3302"], None, now=RUN_DAY)

    assert out.status == "prepared" and sorted(ln.invoice_id for ln in out.lines) == ["B-3302", "B-7710"] and out.left_out == ()


async def test_a_day_that_matches_no_bill_is_said_to_match_no_bill_and_not_that_the_screen_refused_them(story, outbox):
    """With 2024 for the year the run found nothing due, and said "Nothing passed the screen": the agent then proposed the same call again."""
    out = await usecases.prepare_run(T, "controller", [], date(2024, 12, 15), now=RUN_DAY)

    assert out.status == "nothing_to_pay" and out.why.startswith("No open bill is due on or before 2024-12-15") and "screen" in out.why and outbox.objects == {}


async def test_the_run_tool_reads_fifteen_december_as_this_years_and_the_card_says_which_day_it_will_read(story, outbox):
    from app.domains.finance.action_tools import _prepare_payment_run_impl
    from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN

    await hold_paystream()
    said = await _prepare_payment_run_impl(None, "12-15", {"tenant": T, "principal": "controller", "claims": {}}, today=date(2026, 12, 16))
    card = FINANCE_DOMAIN_PLUGIN.tool_display()["prepare_payment_run"].describe({"due_by": "12-15"})

    assert said.startswith("Prepared payment run") and "2,720.00 EUR" in said
    assert card is not None and re.search(r"on or before \d{4}-12-15\b", card.text), "the approver reads a whole day, not the model's 12-15"
    assert any(label == "Due by" and re.fullmatch(r"\d{4}-12-15", value) for label, value in card.fields)


def test_the_hold_card_labels_the_email_as_a_reference_not_as_an_address():
    """The card showed `mp95d29c46...` under "Vendor's email": an approver could read a mail id as the sender's address."""
    from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN

    card = FINANCE_DOMAIN_PLUGIN.tool_display()["hold_payment"].describe({"invoice_id": "B-5001", "reason": "bank_details_changed", "mail_id": "mp95d29c4661863abfeecea83998041e"})

    assert card is not None
    assert ("Vendor's email (reference)", "mp95d29c4661863abfeecea83998041e") in card.fields
    assert not any(label == "Vendor's email" for label, _ in card.fields)
