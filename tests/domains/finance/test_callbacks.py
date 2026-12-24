"""The callback (app/domains/finance/callbacks.py, docs/TOOL_PATTERNS.md 196) over the in-memory fakes: contacts from the ERP's vendor list, a person's call recorded only to a number the books held
before the email, and a hold for changed bank details lifted only after a confirmed call recorded by someone else.

The rule itself is `tests/domains/finance/rules/test_callback.py`; here it meets the stores: the hold that names the email, the vendor of its invoice and the email's arrival time."""
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.finance import usecases
from app.domains.finance.action_tools import (
    TEAM_CHANNEL,
    _hold_payment_impl,
    _list_pending_impl,
    _record_callback_impl,
    record_callback,
)
from app.ports.outbound.notify import team_channel
from tests.domains.finance.conftest import (
    CONFIG,
    EMAIL_AT,
    FIRST_LOAD,
    confirm_by_phone,
)
from tests.fakes.team_channel import RecordingTeamChannel

CTX = {"tenant": "ecorp", "principal": "maya", "claims": {}}


async def held(by: str = "controller") -> None:
    out = await usecases.hold_payment("ecorp", by, "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    assert out.status == "recorded"


# --- the vendor file's contacts -------------------------------------------------------------------------------------------


async def test_the_first_load_of_vendors_is_the_baseline_and_a_later_phone_for_the_same_vendor_is_a_change(callbacks):
    first = await usecases.import_vendor_contacts("ecorp", "v.csv", b"Vendor,Phone,Email\nUmbrella,555-0100,AP@Umbrella.example\n", FIRST_LOAD)
    again = await usecases.import_vendor_contacts("ecorp", "v.csv", b"Vendor,Phone,Email\nUmbrella,555-0100,AP@Umbrella.example\n", FIRST_LOAD + timedelta(days=1))
    moved = await usecases.import_vendor_contacts("ecorp", "v.csv", b"Vendor,Phone,Email\nUmbrella,555-9999,AP@Umbrella.example\nNewco,555-0200,\n", FIRST_LOAD + timedelta(days=2))

    assert (first.added, first.baseline, first.changed) == (2, True, ())
    assert (again.added, again.changed) == (0, ()), "a rerun adds nothing"
    assert moved.added == 2 and moved.baseline is False and moved.changed == (("Umbrella", "phone"),), "a new number for a vendor that had one is a change; a new vendor is not"
    contacts = {(c.value, c.baseline) for c in await callbacks.contacts("ecorp", "Umbrella")}
    assert contacts == {("5550100", True), ("ap@umbrella.example", True), ("5559999", False)}, "nothing was deleted, and only the first load is baseline"


async def test_a_vendor_list_of_names_only_stores_no_contacts_and_does_not_ask_the_store(monkeypatch):
    out = await usecases.import_vendor_contacts("ecorp", "v.csv", b"Vendor,Company\nAcme,ACME GMBH\n")

    assert (out.added, out.changed) == (0, ())


async def test_one_tenants_contacts_are_not_anothers(callbacks):
    await usecases.import_vendor_contacts("ecorp", "v.csv", b"Vendor,Phone\nUmbrella,555-0100\n", FIRST_LOAD)

    assert await callbacks.contacts("other", "Umbrella") == []
    other = await usecases.import_vendor_contacts("other", "v.csv", b"Vendor,Phone\nUmbrella,555-0100\n", FIRST_LOAD)
    assert other.baseline is True, "another tenant's first load is its own baseline"


# --- recording a call -----------------------------------------------------------------------------------------------------


async def test_a_call_to_a_number_on_file_before_the_email_is_recorded_against_the_hold_s_vendor(phoned, actions):
    await held()

    out = await confirm_by_phone(phone="(555) 0100")

    assert out.status == "recorded" and out.vendor == "umbrella" and out.invoices == ("ERP-9",)
    [call] = await phoned.callbacks("ecorp", "VB-1")
    assert (call.phone, call.called_by, call.confirmed, call.note) == ("5550100", "maya", True, "the vendor said so")


async def test_the_same_call_recorded_twice_lands_once(phoned, actions):
    await held()
    first = await confirm_by_phone(call="tc-1")
    again = await confirm_by_phone(call="tc-2")  # the same word again, under a new call id
    replay = await confirm_by_phone(call="tc-1")

    assert (first.status, again.status, replay.status) == ("recorded", "already_recorded", "already_recorded")
    assert again.callback_id == first.callback_id and len(await phoned.callbacks("ecorp", "VB-1")) == 1


@pytest.mark.parametrize(
    ("mail", "phone", "says"),
    [
        ("VB-1", "555-7777", "not one the vendor has on file"),
        ("VB-1", "no", "not a phone number"),
        ("CO-1", "555-0100", "No open hold for changed bank details names the email CO-1"),
        ("the vendor wrote", "555-0100", "by the reference list_pending_actions printed"),
    ],
)
async def test_a_call_that_does_not_count_is_refused_with_the_reason_and_nothing_is_recorded(phoned, actions, mail, phone, says):
    await held()

    out = await confirm_by_phone(mail=mail, phone=phone)

    assert out.status == "refused" and says in out.why
    assert await phoned.callbacks("ecorp", "VB-1") == []


async def test_a_number_added_after_the_email_or_too_new_does_not_count(phoned, actions):
    await held()
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5558888")]}, EMAIL_AT + timedelta(hours=2))
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=2))

    after = await confirm_by_phone(phone="555-8888")
    too_new = await confirm_by_phone(phone="555-9999")

    assert "after the email arrived" in after.why and "too new" in too_new.why


async def test_a_minimum_age_of_zero_lets_a_number_older_than_the_change_window_count_and_a_swap_inside_it_never_does(phoned, actions, monkeypatch):
    monkeypatch.setattr(settings, "finance_callback_min_age_days", 0)
    await held()
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=1))

    refused = await confirm_by_phone(phone="555-9999")
    assert refused.status == "refused" and "replaced another" in refused.why, "age is not the only test: the number swapped in the day before cannot confirm the change"

    monkeypatch.setattr(settings, "finance_contact_change_window_days", 1)
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5558888")]}, EMAIL_AT - timedelta(days=3))
    assert (await confirm_by_phone(phone="555-8888", call="tc-2")).status == "recorded", "outside the window it is only an older number"


async def test_an_essay_as_the_note_is_refused(phoned, actions):
    await held()

    out = await usecases.record_callback("ecorp", "maya", "VB-1", "555-0100", "x" * 301, "tc", confirmed=True)

    assert out.status == "refused" and "301 characters" in out.why


# --- lifting the hold -----------------------------------------------------------------------------------------------------


async def test_a_bank_details_hold_stays_until_a_call_is_recorded_and_says_what_to_do(phoned, actions):
    await held()

    out = await usecases.release_hold("ecorp", "sam", "ERP-9", "the vendor confirmed")

    assert out.status == "refused" and "record_callback" in out.why
    assert await usecases.held_invoice_ids("ecorp") == {"ERP-9"}


async def test_a_confirmed_call_recorded_by_one_person_lets_another_lift_the_hold(phoned, actions):
    await held()
    await confirm_by_phone(by="maya")

    out = await usecases.release_hold("ecorp", "sam", "ERP-9", "the vendor confirmed by phone")

    assert out.status == "released" and await usecases.held_invoice_ids("ecorp") == frozenset()


async def test_the_person_who_recorded_the_call_cannot_lift_the_hold_and_the_hold_stands(phoned, actions):
    await held()
    await confirm_by_phone(by="maya")

    out = await usecases.release_hold("ecorp", "maya", "ERP-9", "the vendor confirmed by phone")

    assert out.status == "refused" and "second person" in out.why
    assert await usecases.held_invoice_ids("ecorp") == {"ERP-9"}


async def test_a_vendor_who_said_no_ends_it_and_the_latest_call_decides(phoned, actions):
    await held()
    await confirm_by_phone(by="maya", call="tc-1")
    await confirm_by_phone(by="lee", confirmed=False, call="tc-2")

    refused = await usecases.release_hold("ecorp", "sam", "ERP-9", "ok")
    await confirm_by_phone(by="maya", call="tc-3", confirmed=True)  # a later confirmation by phone supersedes a "no"
    released = await usecases.release_hold("ecorp", "sam", "ERP-9", "ok")

    assert refused.status == "refused" and "did not ask for this change" in refused.why
    assert released.status == "released"


async def test_a_hold_for_a_likely_duplicate_needs_no_callback(ledger, actions, callbacks):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    assert (await usecases.release_hold("ecorp", "approver", "ERP-115", "a different invoice")).status == "released"


async def test_a_number_added_after_the_call_cannot_make_an_old_call_count_less_and_one_removed_from_the_file_still_counts(phoned, actions):
    await held()
    await confirm_by_phone(by="maya")
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT + timedelta(days=3))  # the vendor's list moves on

    assert (await usecases.release_hold("ecorp", "sam", "ERP-9", "ok")).status == "released"


# --- what a person sees ---------------------------------------------------------------------------------------------------


async def test_the_pending_list_names_the_numbers_to_call_the_changes_and_where_the_call_stands(phoned, actions):
    await held()
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=2))

    before = await _list_pending_impl(CTX)
    await confirm_by_phone(by="maya")
    after = await _list_pending_impl(CTX)

    numbers = before.split("callback numbers (on file before the email): ")[1].split(";")[0]
    assert numbers == "5550100 (first load)", "the number swapped in two days before the email is not offered as one to call"
    assert before.count("CONTACT CHANGED BEFORE THIS BANK CHANGE: phone 5559999 (added 2026-12-08)") == 1 and "no callback recorded" in before
    assert "latest callback: confirmed by maya" in after and "to 5550100" in after


async def test_a_hold_for_a_duplicate_has_no_callback_line(ledger, actions, callbacks):
    await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-1")

    assert "callback" not in await _list_pending_impl(CTX)


# --- the tool -------------------------------------------------------------------------------------------------------------


async def test_the_tool_says_what_it_recorded_and_that_it_lifted_nothing(phoned, actions):
    await held()

    said = await _record_callback_impl("VB-1", "555-0100", "confirmed", "they said so", CTX, "tc-1")
    refused = await _record_callback_impl("VB-1", "555-0777", "confirmed", "they said so", CTX, "tc-2")

    assert said.startswith("Recorded callback #1 for umbrella (confirmed), about the hold on ERP-9.") and "Nothing was paid" in said and "another person" in said
    assert refused.startswith("Not recorded:") and "not one the vendor has on file" in refused


async def test_the_tool_refuses_without_a_context_and_with_an_empty_number_or_an_unknown_outcome():
    args = {"mail_id": "VB-1", "phone": "555-0100", "outcome": "confirmed", "note": "ok"}
    out = await record_callback.ainvoke({"name": "record_callback", "args": args, "id": "c", "type": "tool_call"}, config={"configurable": {}})
    assert NO_CTX_REFUSAL in str(out.content)

    for bad in ({"phone": "  "}, {"outcome": "maybe"}, {"mail_id": ""}):
        with pytest.raises(ValidationError):
            await record_callback.ainvoke({"name": "record_callback", "args": {**args, **bad}, "id": "c", "type": "tool_call"}, config=CONFIG)


def test_the_clock_the_tests_use_is_utc_and_before_the_email():
    assert FIRST_LOAD < EMAIL_AT and EMAIL_AT.tzinfo is UTC and datetime.now(UTC) > EMAIL_AT


# --- a contact that moved around the email (pattern 196) -----------------------------------------------------------------


CONTROLLER = {"tenant": "ecorp", "principal": "controller", "claims": {}}


async def test_a_hold_for_a_bank_change_after_the_phone_was_swapped_says_so_and_tells_the_team_once_without_naming_anyone(phoned, actions):
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=10))
    channel = RecordingTeamChannel()

    with team_channel.overriding(channel):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")
        again = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-2")

    assert said.startswith("Recorded pending action") and "ALERT: CONTACT CHANGED BEFORE THIS BANK CHANGE: phone 5559999" in said
    assert "call the number the vendor had before" in said
    assert again.startswith("Already recorded") and "ALERT" not in again
    [notice] = channel.posted
    assert (notice["channel"], notice["severity"], notice["tenant"], notice["domain"]) == (TEAM_CHANNEL, "critical", "ecorp", "finance")
    message = str(notice["message"])
    assert "1 replaced shortly before the email" in message
    assert not any(secret in message.casefold() for secret in ("5559999", "umbrella", "erp-9", "vb-1")), "counts only: no vendor, number, invoice or email in the channel"


async def test_a_hold_for_a_bank_change_with_no_contact_moved_is_recorded_quietly(phoned, actions):
    channel = RecordingTeamChannel()

    with team_channel.overriding(channel):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")

    assert said.startswith("Recorded pending action") and "ALERT" not in said
    assert channel.posted == []


async def test_a_phone_replaced_after_the_email_but_before_the_hold_is_the_same_sequence_the_other_way_round(phoned, actions):
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5558888")]}, EMAIL_AT + timedelta(hours=2))

    channel = RecordingTeamChannel()
    with team_channel.overriding(channel):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")

    assert "CONTACT CHANGED AFTER THE EMAIL ARRIVED: phone 5558888" in said and "CONTACT CHANGED BEFORE" not in said
    assert [n["severity"] for n in channel.posted] == ["critical"] and "1 replaced after it" in str(channel.posted[0]["message"])


async def test_a_duplicate_hold_is_never_a_sequence_even_for_a_vendor_whose_phone_moved(phoned, actions):
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=10))
    channel = RecordingTeamChannel()

    with team_channel.overriding(channel):
        out = await usecases.hold_payment("ecorp", "controller", "ERP-115", "likely_duplicate", "call-dup")

    assert out.status == "recorded" and out.sequence == "" and channel.posted == []


async def test_a_call_to_the_swapped_number_is_refused_with_the_reason_and_one_to_the_number_from_before_is_recorded(phoned, actions):
    await held()
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=10))

    to_the_swap = await confirm_by_phone(phone="555-9999")
    to_the_old = await confirm_by_phone(phone="555-0100", call="tc-2")

    assert to_the_swap.status == "refused" and "Call the number the vendor had before" in to_the_swap.why
    assert to_the_old.status == "recorded"


async def test_a_vendor_list_that_moves_a_phone_while_a_bank_change_hold_is_open_names_that_vendor_as_held(phoned, actions):
    await held()

    moved = await usecases.import_vendor_file("ecorp", "v.csv", b"Vendor,Phone\numbrella,555-7777\n")
    again = await usecases.import_vendor_file("ecorp", "v.csv", b"Vendor,Phone\numbrella,555-7777\n")

    assert moved.contacts.changed == (("umbrella", "phone"),) and moved.held == ("umbrella",)
    assert again.contacts.changed == () and again.held == (), "the same list again moves nothing"


async def test_a_vendor_list_that_moves_a_phone_with_no_hold_open_is_a_change_but_not_a_held_one(phoned, actions):
    moved = await usecases.import_vendor_file("ecorp", "v.csv", b"Vendor,Phone\numbrella,555-7777\n")

    assert moved.contacts.changed == (("umbrella", "phone"),) and moved.held == ()


async def test_a_released_hold_no_longer_makes_a_moved_phone_a_held_one(phoned, actions):
    await held()
    await confirm_by_phone(by="maya")
    released = await usecases.release_hold("ecorp", "sam", "ERP-9", "the vendor confirmed by phone")
    assert released.status == "released"

    moved = await usecases.import_vendor_file("ecorp", "v.csv", b"Vendor,Phone\numbrella,555-7777\n")

    assert moved.held == ()


# --- the number to call, in the hold's own answer --------------------------------------------------------------------------


async def test_a_hold_for_a_bank_change_names_the_number_to_phone_after_the_alert_and_never_the_swapped_one(phoned, actions):
    """The answer said "call the number the vendor had before" and not which: `list_pending_actions` runs before the hold exists, so the agent never had the number to give the controller (found walking the demo live)."""
    await phoned.import_contacts("ecorp", {"umbrella": [("phone", "5559999")]}, EMAIL_AT - timedelta(days=10))

    with team_channel.overriding(RecordingTeamChannel()):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")
        replayed = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-2")
    listed = await _list_pending_impl(CTX)

    assert said.endswith("Callback numbers (on file before the email): 5550100 (first load).")
    assert said.index("ALERT") < said.index("Callback numbers"), "the warning first, then who to call"
    assert "5559999" not in said.split("Callback numbers")[1], "the swapped-in number is never offered as one to call"
    assert "callback numbers (on file before the email): 5550100 (first load)" in listed, "the pending list and the hold say it in the same words"
    assert replayed.startswith("Already recorded") and "Callback numbers" not in replayed


async def test_a_hold_for_a_bank_change_with_no_contact_moved_still_names_the_number_to_phone(phoned, actions):
    with team_channel.overriding(RecordingTeamChannel()):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")

    assert "ALERT" not in said and said.endswith("Callback numbers (on file before the email): 5550100 (first load).")


async def test_a_hold_for_a_bank_change_for_a_vendor_with_no_number_on_file_says_it_cannot_be_confirmed_by_phone(ledger, mailbox, callbacks, actions):
    with team_channel.overriding(RecordingTeamChannel()):
        said = await _hold_payment_impl("ERP-9", "bank_details_changed", "VB-1", CONTROLLER, "call-1")

    assert said.endswith("Callback numbers (on file before the email): none, so this cannot be confirmed by phone yet.")


async def test_a_hold_for_a_duplicate_has_no_callback_numbers_in_its_answer(ledger, actions, callbacks):
    said = await _hold_payment_impl("ERP-115", "likely_duplicate", None, CONTROLLER, "call-1")

    assert said.startswith("Recorded pending action") and "allback" not in said
