"""The finance writes: `hold_payment` and `release_hold` record what the rules or the vendor's email support and nothing else, once, for one tenant. The model names an invoice;
whether it is a copy, what backs a bank-details hold, and the amount are re-derived here from the same rules the reads use."""
from decimal import Decimal

from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.finance import usecases
from app.domains.finance.action_tools import (
    ACTION_TOOL_CAPABILITIES,
    ACTION_TOOLS,
    _hold_payment_impl,
    _list_pending_impl,
    hold_payment,
    list_pending_actions,
)
from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN, FINANCE_MANIFEST
from app.domains.finance.rules.reconciliation import Invoice, InvoiceKind
from tests.domains.finance.conftest import CONFIG

CTX = {"tenant": "ecorp", "principal": "controller", "claims": {}}


def test_the_four_writes_are_mutating_and_not_auto_approvable():
    assert ACTION_TOOL_CAPABILITIES == {"hold_payment": "mutating", "release_hold": "mutating", "record_callback": "mutating", "prepare_payment_run": "mutating", "list_pending_actions": "read_only", "get_hold_evidence": "read_only"}
    assert {t.name for t in ACTION_TOOLS} == set(ACTION_TOOL_CAPABILITIES)
    assert {"hold_payment", "release_hold", "record_callback", "prepare_payment_run"} <= set(FINANCE_MANIFEST.allowed_tools)
    assert "post_match" not in FINANCE_MANIFEST.allowed_tools, "the books record a match when it is made there; a second record added nothing"
    assert FINANCE_DOMAIN_PLUGIN.tool_capabilities()["release_hold"] == "mutating"
    assert FINANCE_DOMAIN_PLUGIN.tool_capabilities()["hold_payment"] == "mutating"
    assert FINANCE_DOMAIN_PLUGIN.tool_capabilities()["record_callback"] == "mutating"
    assert not FINANCE_MANIFEST.auto_approvable, "a hold is read back by the payment run: it is not a note nobody acts on"


# --- hold_payment ---------------------------------------------------------------------------------------------------------


async def test_a_later_copy_of_an_invoice_can_be_held_as_a_likely_duplicate_for_what_is_still_owed(ledger, actions):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    assert out.status == "recorded"
    [(_, row, key, _)] = actions.rows
    assert (row.kind, row.invoice_id, row.reason, row.amount) == ("hold_payment", "ERP-115", "likely_duplicate", Decimal("1180.00"))
    assert key == "hold_payment:ERP-115"


async def test_the_original_of_a_duplicate_group_is_never_held_as_a_duplicate(ledger, actions):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-114", "likely_duplicate", "call-1")

    assert out.status == "refused" and "original" in out.why and "ERP-115" in out.why
    assert actions.rows == []


async def test_an_invoice_the_rules_do_not_see_as_a_copy_is_refused_for_that_reason(ledger, actions):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "likely_duplicate", "call-1")

    assert out.status == "refused" and "copy" in out.why and actions.rows == []


async def test_a_changed_bank_detail_holds_any_unsettled_invoice_and_a_settled_one_has_nothing_to_block(ledger, actions, mailbox):
    held = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-1", "VB-1")
    settled = await usecases.hold_payment("ecorp", "controller", "ERP-20", "bank_details_changed", "call-2", "VB-1")

    assert held.status == "recorded" and settled.status == "refused" and "already settled" in settled.why
    assert [row.invoice_id for _, row, _, _ in actions.rows] == ["ERP-9"]


async def test_a_second_hold_on_the_same_invoice_for_another_reason_is_the_same_hold(ledger, actions, mailbox):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")
    again = await usecases.hold_payment("ecorp", "controller", "ERP-115", "bank_details_changed", "call-2", "VB-1")

    assert again.status == "already_recorded" and len(actions.rows) == 1


async def test_a_reason_outside_the_list_is_refused_before_the_ledger_is_read(actions):
    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "because", "call-1")  # no ledger fixture: it must not get that far

    assert out.status == "refused" and "likely_duplicate" in out.why


# --- the tools ------------------------------------------------------------------------------------------------------------


async def test_the_impls_take_the_tenant_and_principal_from_the_context_and_say_nothing_was_paid(ledger, actions):
    held = await _hold_payment_impl("ERP-115", "likely_duplicate", None, CTX, "call-1")

    assert held.startswith("Recorded pending action #1") and "nothing was paid, posted or sent" in held and "1,180.00" in held
    assert {owner for owner, _, _, _ in actions.rows} == {"ecorp"}


async def test_a_refusal_is_returned_as_text_the_model_can_relay(ledger, actions):
    said = await _hold_payment_impl("ERP-NOPE", "likely_duplicate", None, CTX, "call-1")

    assert said.startswith("Not recorded:") and "ERP-NOPE" in said


async def test_a_replayed_call_says_it_was_already_recorded(ledger, actions):
    await _hold_payment_impl("ERP-115", "likely_duplicate", None, CTX, "call-1")
    again = await _hold_payment_impl("ERP-115", "likely_duplicate", None, CTX, "call-1")

    assert again == "Already recorded as pending action #1; nothing new was recorded."


async def test_the_list_shows_the_open_actions_of_the_callers_tenant_with_their_source(ledger, actions):
    await _hold_payment_impl("ERP-115", "likely_duplicate", None, CTX, "call-1")
    await usecases.hold_payment("someone-else", "p", "ERP-115", "likely_duplicate", "call-2")  # refused: no such ledger there

    listed = await _list_pending_impl(CTX)

    assert "1 open pending action(s)" in listed and "hold_payment: invoice ERP-115" in listed
    assert "Source: fin_pending_actions (1 open rows)." in listed
    assert (await _list_pending_impl({**CTX, "tenant": "empty"})).startswith("No open pending actions.")


async def test_the_read_tool_answers_through_the_registry_and_every_tool_refuses_without_a_context(ledger, actions):
    assert "No open pending actions" in await list_pending_actions.ainvoke({}, config=CONFIG)
    assert await list_pending_actions.ainvoke({}, config={"configurable": {}}) == NO_CTX_REFUSAL
    refused = await hold_payment.ainvoke(
        {"name": "hold_payment", "args": {"invoice_id": "ERP-115", "reason": "likely_duplicate"}, "id": "call-1", "type": "tool_call"}, config={"configurable": {}}
    )
    assert NO_CTX_REFUSAL in str(refused.content)
    assert actions.rows == []


async def test_a_credit_note_cannot_be_held_because_nothing_is_paid_on_it(ledger, actions, mailbox):
    credit = Invoice("CN-1", "acme", "CN-0001", Decimal("300.00"), "USD", InvoiceKind.CREDIT_NOTE)
    await ledger.import_ledger("ecorp", {}, [credit], [], [])

    out = await usecases.hold_payment("ecorp", "controller", "CN-1", "bank_details_changed", "call-1", "VB-1")

    assert out.status == "refused" and "credit note" in out.why
    assert actions.rows == []
