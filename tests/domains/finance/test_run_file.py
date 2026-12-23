"""The payment run through the use case (app/domains/finance/payment_run.py, docs/TOOL_PATTERNS.md 198), over the in-memory stores and a real screen.

The point of the run is the line it will not cross: a held invoice, one already paid, one in an earlier run still waiting for the bank, one with no account on file, never reach the bank file. Held here:
the file holds only clean payments and says why the others are not in it, the same set of invoices is one run, the next run does not pay Monday's invoices again, and the account money leaves from is the
operator's setting and nothing the model can name."""
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import pytest

from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.rules.payment_files import parse_batch
from tests.domains.finance.conftest import CONFIG, GB, NOW, run

NS = {"p": "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"}


async def test_a_clean_invoice_is_written_at_what_is_owed_to_the_account_on_file_and_the_file_reads_back_as_that_payment(ready, runs):
    out = await run()

    assert out.status == "prepared" and len(out.lines) == 1 and out.lines[0].invoice_id == "ERP-110"
    assert out.file_key == f"finance-drop/outbox/run-{out.run_id}.xml" and out.execute_on == date(2026, 12, 15)
    lines, unread = parse_batch("run.xml", ready.objects[out.file_key])
    assert unread == [] and [(ln.payee, ln.account, str(ln.amount), ln.currency, ln.reference) for ln in lines] == [("Acme Corp", "DE75512108001245126199", "900.00", "USD", f"INV-0110 {out.lines[0].end_to_end_id}")]
    root = ET.fromstring(ready.objects[out.file_key])
    assert root.find("p:CstmrCdtTrfInitn/p:PmtInf/p:DbtrAcct/p:Id/p:IBAN", NS).text == GB, "the money leaves from the operator's account for that currency"
    assert await runs.run("ecorp", out.run_id) is not None


async def test_a_held_invoice_is_never_in_the_file_and_the_answer_says_why(ready):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    out = await run(("ERP-110", "ERP-115"))

    assert [ln.invoice_id for ln in out.lines] == ["ERP-110"]
    [held] = [x for x in out.left_out if x.invoice_id == "ERP-115"]
    assert "on hold" in held.why and "likely_duplicate" in held.why
    assert "INV-0115" not in ready.objects[out.file_key].decode() and "<Ustrd>114 " not in ready.objects[out.file_key].decode()


async def test_an_invoice_with_no_account_on_file_or_no_paying_account_for_its_currency_or_already_settled_or_unknown_is_left_out_with_the_reason(ready, monkeypatch):
    monkeypatch.setattr(settings, "finance_payer_accounts", f"USD={GB}")  # no EUR account
    await usecases.import_vendor_accounts("ecorp", [("globex", "IT60X0542811101000000123456", date(2026, 10, 15))])

    out = await usecases.prepare_run("ecorp", "controller", ["ERP-110", "ERP-301", "ERP-303", "ERP-101", "ERP-999"], None, now=NOW)

    assert [ln.invoice_id for ln in out.lines] == ["ERP-110"]
    why = {x.invoice_id: x.why for x in out.left_out}
    assert "no paying account is set up for EUR" in why["ERP-301"] and "no account of initech is on file" in why["ERP-303"]
    assert "already settled" in why["ERP-101"] and "no such invoice" in why["ERP-999"], "every invoice named is accounted for: none is silently dropped"


async def test_the_same_invoices_again_the_same_day_are_not_paid_twice_because_the_first_run_is_still_waiting_for_the_bank(ready, runs):
    first = await run()
    again = await run()

    assert first.status == "prepared" and again.status == "nothing_to_pay" and f"already in payment run {first.run_id}" in again.left_out[0].why
    assert len(runs.tenants["ecorp"]) == 1 and len(ready.objects) == 1, "one run, one file"


async def test_two_calls_at_once_that_both_passed_the_wait_make_one_run_and_the_second_says_so(ready, runs, monkeypatch):
    first = await run()
    async def nothing_waiting(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(runs, "in_flight", nothing_waiting)  # the second call read the store before the first wrote

    second = await run()

    assert first.status == "prepared" and second.status == "already_prepared" and second.run_id == first.run_id and len(runs.tenants["ecorp"]) == 1


async def test_after_the_wait_a_run_that_never_reached_the_bank_no_longer_blocks_its_invoices_and_the_new_day_is_a_new_run(ready, runs, monkeypatch):
    monkeypatch.setattr(settings, "finance_run_wait_days", 3)
    first = await run()

    soon = await run(now=NOW + timedelta(days=2))
    later = await run(now=NOW + timedelta(days=4))

    assert soon.status == "nothing_to_pay" and later.status == "prepared" and later.run_id != first.run_id and later.execute_on == date(2026, 12, 19)
    assert len(runs.tenants["ecorp"]) == 2


async def test_nothing_clean_writes_no_file_and_says_so(ready):
    out0 = await usecases.hold_payment("ecorp", "controller", "ERP-110", "bank_details_changed", "call-1", "VB-1")
    assert out0.status == "recorded"

    out = await run()

    assert out.status == "nothing_to_pay" and out.lines == () and ready.objects == {}
    assert "on hold" in out.left_out[0].why and "bank_details_changed" in out.left_out[0].why


@pytest.mark.parametrize(
    ("ids", "due_by", "says"),
    [((), None, "Say which invoices"), (tuple(f"ERP-{i}" for i in range(101)), None, "up to 100")],
)
async def test_a_run_that_names_nothing_or_too_much_is_refused(ready, ids, due_by, says):
    out = await run(ids, due_by)

    assert out.status == "refused" and says in out.why


@pytest.mark.parametrize(("name", "accounts", "says"), [("", f"USD={GB}", "No paying account"), ("N", "", "No paying account"), ("N", "USD=GB82WEST12345698765433", "FINANCE_PAYER_ACCOUNTS")])
async def test_without_the_operators_paying_account_or_with_a_wrong_one_no_file_is_written_and_the_account_is_never_printed(ready, monkeypatch, name, accounts, says):
    monkeypatch.setattr(settings, "finance_payer_name", name)
    monkeypatch.setattr(settings, "finance_payer_accounts", accounts)

    out = await run()

    assert out.status == "refused" and says in out.why and "WEST" not in out.why and ready.objects == {}


async def test_a_due_date_asks_for_every_open_bill_due_by_then(ready):
    out = await run((), date(2030, 1, 1))

    assert out.status in {"prepared", "nothing_to_pay"} and all(ln.invoice_id for ln in out.lines)


async def test_the_tool_says_what_was_prepared_what_was_left_out_and_that_nothing_was_paid(ready):
    from app.domains.finance.action_tools import _prepare_payment_run_impl

    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")
    ctx = CONFIG["configurable"]["ctx"]

    said = await _prepare_payment_run_impl(["ERP-110", "ERP-115"], None, ctx)
    again = await _prepare_payment_run_impl(["ERP-110", "ERP-115"], None, ctx)
    refused = await _prepare_payment_run_impl(None, None, ctx)

    assert said.startswith("Prepared payment run ") and "1 payment(s), 900.00 USD" in said and "Left out (1)" in said and "on hold" in said and "Nothing was paid" in said
    assert "INV-0115" not in ready.objects[next(iter(ready.objects))].decode()
    assert again.startswith("Nothing passed the screen") and "already in payment run" in again and "Left out (2)" in again
    assert refused.startswith("Not prepared: Say which invoices")


async def test_the_answer_frames_what_it_quotes_from_the_ledger_as_data(ready):
    from app.domains.finance.action_tools import _prepare_payment_run_impl

    said = await _prepare_payment_run_impl(["ERP-110", "ERP-999"], None, CONFIG["configurable"]["ctx"])

    assert "<retrieved_document>" in said and "no such invoice" in said
