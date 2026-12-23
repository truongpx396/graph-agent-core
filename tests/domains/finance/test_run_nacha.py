"""A payment run that is a NACHA file (app/domains/finance/payment_run.py, docs/TOOL_PATTERNS.md 201), through the use case over the in-memory stores and a real screen.

With an ACH origin set, a run of US dollar payments is written for a US bank instead of a SEPA one. What is held: the file is well formed by a validator written apart from the writer, a vendor whose account
is not a US routing and account number is left out and said so, a run does not mix currencies into a file that cannot hold them, a weekend becomes the Monday, the setting is never echoed, and the bank's
statement line is traced back to the run by the identification the entry carries."""
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.action_tools import _prepare_payment_run_impl
from app.domains.finance.rules.reconciliation import BankLine, Direction
from tests.domains.finance.conftest import CONFIG, run
from tests.domains.finance.rules import nacha_check

ORIGIN = "021000021:1234567890:Jpmorgan Chase"
US = "011401533:000123456789"


@pytest.fixture
async def ach(ready, monkeypatch):
    """The `ready` books with an ACH origin set and acme's account on file as a US routing and account (paid on after its IBAN, so it is the one the screen compares with)."""
    monkeypatch.setattr(settings, "finance_ach_origin", ORIGIN)
    await usecases.import_vendor_accounts("ecorp", [("acme", US, date(2026, 11, 1))])
    return ready


async def test_a_dollar_run_is_a_nacha_file_of_the_vendors_us_account_and_nothing_of_the_sepa_file(ach, runs):
    out = await run()

    assert out.status == "prepared" and out.file_format == "nacha" and out.file_key == f"finance-drop/outbox/run-{out.run_id}.ach" and out.execute_on == date(2026, 12, 15)
    text = ach.objects[out.file_key].decode()
    assert "<Document" not in text and nacha_check.problems(text) == []
    [entry] = nacha_check.read(text)
    assert (entry.routing, entry.account, entry.cents, entry.name) == ("011401533", "000123456789", 90000, "ACME CORP")
    assert entry.identification == out.lines[0].end_to_end_id.replace("-", "").upper() and entry.addenda == [f"INV-0110 {out.lines[0].end_to_end_id.upper()}"]
    stored = await runs.run("ecorp", out.run_id)
    assert stored is not None and [ln.account for ln in stored.lines] == [US] and stored.file_key.endswith(".ach")


async def test_the_banks_statement_line_is_traced_to_the_run_by_the_entrys_identification_without_its_hyphen(ach):
    out = await run()
    ref = out.lines[0].end_to_end_id
    await usecases.import_ledger("ecorp", {}, [], [BankLine("ACH-1", date(2026, 12, 15), Decimal("900.00"), "USD", f"ACH CREDIT IND ID: {ref.replace('-', '').upper()} ACME CORP", "ACME CORP", Direction.OUT)], [])

    got = await usecases.trace_period("ecorp", date(2026, 12, 15), date(2026, 12, 15))

    assert [(t.bank.id, t.how, t.payment.run_id) for t in got.trace.traced] == [("ACH-1", "reference", out.run_id)] and got.trace.problems == 0


async def test_a_run_prepared_on_a_friday_asks_for_the_monday(ach):
    out = await run(now=datetime(2026, 12, 18, 9, 30, tzinfo=UTC))

    assert out.execute_on == date(2026, 12, 21)
    assert next(r for r in ach.objects[out.file_key].decode().splitlines() if r[0] == "5")[69:75] == "261221"


async def test_a_vendor_whose_account_on_file_is_an_iban_is_left_out_of_a_nacha_file_with_the_reason(ready, monkeypatch):
    monkeypatch.setattr(settings, "finance_ach_origin", ORIGIN)  # acme's only account on file is a German IBAN

    out = await run()

    assert out.status == "nothing_to_pay" and ready.objects == {}
    assert "not a US routing number and account" in out.left_out[0].why and "NACHA file cannot pay it" in out.left_out[0].why


async def test_a_run_of_dollars_and_euros_is_a_nacha_file_of_the_dollars_and_the_euro_payment_waits_for_its_own_run(ach):
    await usecases.import_vendor_accounts("ecorp", [("globex", "IT60X0542811101000000123456", date(2026, 10, 15))])

    out = await run(("ERP-110", "ERP-301"))

    assert [ln.invoice_id for ln in out.lines] == ["ERP-110"] and out.file_format == "nacha"
    [euro] = [x for x in out.left_out if x.invoice_id == "ERP-301"]
    assert "NACHA file, which holds US dollars only" in euro.why and "EUR payments in their own run" in euro.why


async def test_a_run_with_no_dollar_payment_is_the_sepa_file_even_with_an_ach_origin_set(ach):
    await usecases.import_vendor_accounts("ecorp", [("globex", "IT60X0542811101000000123456", date(2026, 10, 15))])

    out = await run(("ERP-301",))

    assert out.status == "prepared" and out.file_format == "pain.001" and out.file_key.endswith(".xml") and "<Document" in ach.objects[out.file_key].decode()


async def test_an_ach_origin_alone_is_enough_to_pay_dollars_and_no_usd_paying_account_is_needed(ach, monkeypatch):
    monkeypatch.setattr(settings, "finance_payer_accounts", "")

    out = await run()

    assert out.status == "prepared" and out.file_format == "nacha"


@pytest.mark.parametrize("origin", ["021000022:1234567890:Chase", "021000021:99:Chase", "021000021:1234567890:"])
async def test_a_wrong_ach_origin_writes_no_file_and_the_setting_is_never_printed(ach, monkeypatch, origin):
    monkeypatch.setattr(settings, "finance_ach_origin", origin)

    out = await run()

    assert out.status == "refused" and "FINANCE_ACH_ORIGIN" in out.why and "1234567890" not in out.why and "021000022" not in out.why and ach.objects == {}


async def test_the_tool_names_the_nacha_format(ach):
    said = await _prepare_payment_run_impl(["ERP-110"], None, CONFIG["configurable"]["ctx"])

    assert said.startswith("Prepared payment run ") and "a NACHA file for US ACH" in said and "Nothing was paid" in said


async def test_without_an_origin_the_dollar_run_is_the_sepa_file_it_always_was_and_the_tool_says_so(ready):
    said = await _prepare_payment_run_impl(["ERP-110"], None, CONFIG["configurable"]["ctx"])

    assert "a SEPA pain.001 file" in said and ".xml" in said
