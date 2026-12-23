"""Closing the loop on actions: a hold can be lifted, the payment run can read the open holds, the recorded matches leave as a journal, and the model no longer chooses the period or
the reason for a bank-details hold. Over the in-memory fakes; the SQL is `tests/integration/test_finance_ledger_real_postgres.py` and `test_store_actions.py` (statement shape)."""
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.finance import usecases
from app.domains.finance.action_tools import (
    _hold_payment_impl,
    _list_pending_impl,
    _release_hold_impl,
    hold_payment,
    release_hold,
)
from app.domains.finance.ports import PeriodUnresolvedError
from app.domains.finance.rules.reconciliation import BankLine
from app.domains.finance.tools import (
    find_duplicate_payments,
    list_exceptions,
    reconciliation_summary,
)
from tests.domains.finance.conftest import CONFIG, confirm_by_phone

CTX = {"tenant": "ecorp", "principal": "controller", "claims": {}}


# --- the period is resolved in code ---------------------------------------------------------------------------------------


async def test_a_period_the_request_names_is_used_as_given_when_the_ledger_has_lines_in_it(ledger):
    period = await usecases.resolve_period("ecorp", date(2026, 11, 5), date(2026, 11, 15))

    assert (period.start, period.end) == (date(2026, 11, 5), date(2026, 11, 15))
    assert period.line().startswith("Period: 2026-11-05 to 2026-11-15 (the days given in the request")


async def test_no_period_named_is_the_month_so_far_up_to_the_latest_bank_line(ledger):
    """A daily question ("where do we stand?") is about now: the month of the newest line, from its first day to that line, not a month someone has yet to close."""
    november = await usecases.resolve_period("ecorp", None, None)
    await usecases.import_ledger("ecorp", {}, [], [BankLine("D-1", date(2026, 12, 3), Decimal("5.00"), "USD", "x", "x")], [])
    december = await usecases.resolve_period("ecorp", None, None)

    assert (november.start, november.end) == (date(2026, 11, 1), date(2026, 11, 30)) and "2026-11-30" in november.how
    assert (december.start, december.end) == (date(2026, 12, 1), date(2026, 12, 3)) and "the month so far" in december.how


@pytest.mark.parametrize(("start", "end"), [(date(2026, 12, 1), date(2026, 12, 31)), (date(2025, 1, 1), date(2025, 12, 31)), (date(2026, 11, 1), date(2026, 11, 10))])
async def test_a_period_outside_every_line_is_refused_with_what_the_ledger_does_hold(ledger, start, end):
    """The failure it closes: a model that guessed the wrong year was answered with zeroes and nobody saw."""
    with pytest.raises(PeriodUnresolvedError, match=r"holds bank lines from 2026-11-11 to 2026-11-30; nothing is dated between"):
        await usecases.resolve_period("ecorp", start, end)


async def test_one_day_without_the_other_is_refused_in_words(ledger):
    with pytest.raises(PeriodUnresolvedError, match="both the first and the last day of the period, or neither"):
        await usecases.resolve_period("ecorp", date(2026, 11, 1), None)


async def test_an_empty_ledger_has_no_period(actions):
    from app.domains.finance.ports import ledger_store
    from tests.fakes.ledger import InMemoryLedgerStore

    with ledger_store.overriding(InMemoryLedgerStore()), pytest.raises(PeriodUnresolvedError, match="no bank lines"):
        await usecases.resolve_period("ecorp", None, None)


async def test_the_three_period_tools_answer_with_no_days_and_say_which_period_they_used(ledger):
    for tool in (reconciliation_summary, list_exceptions, find_duplicate_payments):
        out = await tool.ainvoke({}, config=CONFIG)  # a model that leaves both out, as a local one does

        assert out.startswith("Period: 2026-11-01 to 2026-11-30 (the month so far"), tool.name


async def test_written_nulls_mean_no_period_and_one_sided_or_wrong_year_periods_are_refused_not_answered(ledger):
    same = await reconciliation_summary.ainvoke({"start": "null", "end": ""}, config=CONFIG)
    half = await reconciliation_summary.ainvoke({"start": "2026-11-01", "end": None}, config=CONFIG)
    wrong_year = await list_exceptions.ainvoke({"start": "2025-11-01", "end": "2025-11-30", "kind": None}, config=CONFIG)

    assert same.startswith("Period: 2026-11-01 to 2026-11-30")
    assert half.startswith("Give both the first and the last day")
    assert "nothing is dated between 2025-11-01 and 2025-11-30" in wrong_year and "Source:" not in wrong_year


# --- the reason for a bank-details hold is the vendor's email, not the model's reading ------------------------------------


async def test_a_bank_details_hold_names_the_vendors_email_and_keeps_it_as_evidence(phoned, actions):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", " VB-1 ")

    assert out.status == "recorded"
    assert actions.rows[0][1].evidence == "mail:VB-1"
    assert "(mail:VB-1)" in await _list_pending_impl(CTX)


@pytest.mark.parametrize(
    ("mail_id", "says"),
    [
        (None, "needs the vendor's email"),
        ("", "needs the vendor's email"),
        ("the vendor wrote to us", "needs the vendor's email"),  # a sentence is not a reference
        ("NOPE-9", "no mail item NOPE-9"),
        ("CO-1", "filed as complaint, not a vendor's email"),
    ],
)
async def test_a_bank_details_hold_without_a_real_vendor_email_is_refused(ledger, actions, mailbox, mail_id, says):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", mail_id)

    assert out.status == "refused" and says in out.why
    assert actions.rows == []


@pytest.mark.parametrize("category", ["vendor_bank_change", "vendor_billing"])
async def test_a_bank_details_hold_is_backed_by_either_kind_of_vendor_mail_because_the_question_playbook_hands_a_found_change_over(ledger, actions, mailbox, category):
    """A message filed as a statement question that names a new account is held by the bank-change playbook, still citing the mail it was started from."""
    mailbox.seed("ecorp", "VB-Q", category=category, sender="ar@umbrella.example")

    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-Q")

    assert out.status != "refused", out.why


async def test_another_tenants_email_does_not_back_a_hold(ledger, actions, mailbox):
    mailbox.seed("someone-else", "VB-OTHER", category="vendor_billing")

    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-OTHER")

    assert out.status == "refused" and "no mail item VB-OTHER" in out.why


async def test_a_duplicate_hold_needs_no_email_and_the_tool_passes_the_reference_through(ledger, actions, mailbox):
    plain = await _hold_payment_impl("ERP-115", "likely_duplicate", None, CTX, "call-1")
    with_mail = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CTX, "call-2")
    without = await _hold_payment_impl("ERP-108", "bank_details_changed", None, CTX, "call-3")

    assert plain.startswith("Recorded pending action #1") and with_mail.startswith("Recorded pending action #2")
    assert without.startswith("Not recorded:") and "mail_id" in without


async def test_the_hold_tool_accepts_a_call_that_leaves_mail_id_out(ledger, actions, mailbox):
    out = await hold_payment.ainvoke({"name": "hold_payment", "args": {"invoice_id": "ERP-115", "reason": "likely_duplicate"}, "id": "call-1", "type": "tool_call"}, config=CONFIG)

    assert "Recorded pending action #1" in str(out.content)


# --- a cap on how many holds one person proposes in a day -----------------------------------------------------------------


async def test_a_person_who_proposes_more_holds_than_the_cap_in_a_day_is_refused_until_a_person_looks(ledger, actions, mailbox, monkeypatch):
    monkeypatch.setattr(settings, "finance_max_holds_per_day", 2)
    first = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")
    second = await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-2")
    third = await usecases.hold_payment("ecorp", "controller", "ERP-108", "bank_details_changed", "call-3", "VB-1")
    replay = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-4", "VB-1")
    other = await usecases.hold_payment("ecorp", "someone-else", "ERP-108", "bank_details_changed", "call-5", "VB-1")

    assert (first.status, second.status) == ("recorded", "recorded")
    assert third.status == "refused" and "limit is 2" in third.why and "FINANCE_MAX_HOLDS_PER_DAY" in third.why
    assert replay.status == "already_recorded", "a hold already open is not a new one, so the cap never refuses a replay"
    assert other.status == "recorded", "the cap is per person"


async def test_a_released_hold_still_counts_toward_the_cap(phoned, actions, monkeypatch):
    monkeypatch.setattr(settings, "finance_max_holds_per_day", 1)
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")
    await confirm_by_phone()
    assert (await usecases.release_hold("ecorp", "controller", "ERP-9", "the vendor confirmed it")).status == "released"

    again = await usecases.hold_payment("ecorp", "controller", "ERP-108", "bank_details_changed", "call-2", "VB-1")

    assert again.status == "refused", "otherwise hold, release, hold, release would get round it"


# --- release_hold ---------------------------------------------------------------------------------------------------------


async def test_a_release_frees_the_invoice_keeps_who_and_why_and_lets_it_be_held_again(phoned, actions):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")
    await confirm_by_phone()

    out = await usecases.release_hold("ecorp", "approver", "ERP-9", "  the controller   phoned the vendor\n and confirmed ")

    assert out.status == "released" and out.action_ids == (1,) and out.amount is not None and out.invoice_id == "ERP-9"
    assert actions.released == {1: ("approver", "the controller phoned the vendor and confirmed")}, "the sentence is kept on one line"
    assert await usecases.held_invoice_ids("ecorp") == frozenset()
    again = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-2", "VB-1")
    assert again.status == "recorded" and again.action_id == 2, "a vendor can change its details twice: the released hold gave up its key"


@pytest.mark.parametrize(("why", "says"), [("", "says why"), ("   ", "says why"), ("x" * 301, "301 characters")])
async def test_a_release_without_a_reason_or_with_an_essay_is_refused_and_the_hold_stands(phoned, actions, why, says):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")

    out = await usecases.release_hold("ecorp", "approver", "ERP-9", why)

    assert out.status == "refused" and says in out.why
    assert await usecases.held_invoice_ids("ecorp") == {"ERP-9"}


async def test_there_is_nothing_to_release_on_an_invoice_with_no_open_hold_or_in_another_tenant(phoned, actions):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")
    await confirm_by_phone()

    none = await usecases.release_hold("ecorp", "approver", "ERP-115", "reason")
    other_tenant = await usecases.release_hold("someone-else", "approver", "ERP-9", "reason")
    first = await usecases.release_hold("ecorp", "approver", "ERP-9", "reason")
    twice = await usecases.release_hold("ecorp", "approver", "ERP-9", "reason")

    assert none.status == "refused" and "no open hold on invoice ERP-115" in none.why
    assert other_tenant.status == "refused" and first.status == "released" and twice.status == "refused"


async def test_the_release_tool_says_what_it_allowed_and_what_it_did_not_do(ledger, actions):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    said = await _release_hold_impl("ERP-115", "it is a different invoice", CTX)
    refused = await _release_hold_impl("ERP-115", "again", CTX)

    assert said.startswith("Released the hold on invoice ERP-115 (pending action #1), 1,180.00 USD.") and "may pay it" in said and "Nothing was paid" in said
    assert refused.startswith("Not released:") and "no open hold" in refused


async def test_the_release_tool_refuses_without_a_context_and_without_a_reason():
    out = await release_hold.ainvoke({"name": "release_hold", "args": {"invoice_id": "ERP-115", "why": "ok"}, "id": "c", "type": "tool_call"}, config={"configurable": {}})
    assert NO_CTX_REFUSAL in str(out.content)

    with pytest.raises(ValidationError):
        await release_hold.ainvoke({"name": "release_hold", "args": {"invoice_id": "ERP-115", "why": "  "}, "id": "c", "type": "tool_call"}, config=CONFIG)


# --- what the payment run and the ERP read -------------------------------------------------------------------------------


async def test_the_open_holds_are_a_file_the_payment_run_can_read(phoned, actions):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-2", "VB-1")
    await usecases.release_hold("ecorp", "approver", "ERP-115", "different invoice")  # a likely duplicate needs no callback

    lines = (await usecases.holds_export("ecorp")).splitlines()

    assert lines[0] == "invoice_id,invoice_number,vendor,amount,currency,reason,evidence,proposed_by,action_id,held_since"
    assert len(lines) == 2 and lines[1].startswith("ERP-9,") and ",bank_details_changed,mail:VB-1,controller,2," in lines[1]
    assert await usecases.holds_export("someone-else") == lines[0] + "\n"

