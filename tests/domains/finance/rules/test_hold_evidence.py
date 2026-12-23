"""The evidence record of a hold (app/domains/finance/rules/hold_evidence.py): the timeline and the verdict, from stored facts and the callback rule alone. Pure: no store, no clock."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.domains.finance.rules.callback import Callback, Contact
from app.domains.finance.rules.hold_evidence import (
    NOT_STORED,
    EvidenceFacts,
    build_record,
    evidence_text,
    hold_stage,
)

EMAIL = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
LONG_AGO = datetime(2026, 9, 1, tzinfo=UTC)
ORIGINAL = Contact("phone", "5550100", LONG_AGO, baseline=True)
SWAPPED = Contact("phone", "5559999", EMAIL - timedelta(days=10))


def facts(**over) -> EvidenceFacts:
    base = {
        "hold_id": 7, "invoice_id": "ERP-9", "invoice_number": "INV-9", "vendor": "umbrella", "amount": Decimal("1240.00"), "currency": "EUR", "reason": "bank_details_changed",
        "proposed_by": "controller", "proposed_at": EMAIL + timedelta(hours=1), "mail_id": "VB-1", "mail_received": EMAIL, "mail_sender": "billing@umbrella.example",
        "mail_risk": "clean", "mail_flags": ("first_time_sender",), "contacts": (ORIGINAL,),
    }
    return EvidenceFacts(**{**base, **over})


def call(by="maya", phone="5550100", confirmed=True, at=EMAIL + timedelta(hours=3), note="they asked for it") -> Callback:
    return Callback(phone, by, at, confirmed, note)


def kinds(record) -> list[str]:
    return [e.kind for e in record.events]


def test_an_open_hold_with_no_call_says_so_and_lists_the_numbers_the_firm_already_had():
    record = build_record(facts())

    assert record.verdict.startswith("OPEN. No callback is recorded")
    assert kinds(record) == ["email_received", "hold_proposed"]
    assert record.numbers_on_file == ("5550100 (on file since the first load of vendors)",)
    assert not record.released


def test_a_confirmed_call_on_file_before_the_email_lets_another_person_lift_the_hold_and_says_who_called():
    record = build_record(facts(callbacks=(call(),)))

    assert record.verdict.startswith("OPEN. A callback by maya on 2026-12-10 to 5550100 (on file since the first load of vendors) would let another person lift the hold")
    [event] = [e for e in record.events if e.kind == "callback"]
    assert event.by == "maya" and "the vendor confirmed it asked for the change" in event.detail and "this call counts" in event.detail and "note: they asked for it" in event.detail


def test_a_hold_lifted_by_a_second_person_after_a_counting_call_is_released_after_it_and_the_timeline_runs_in_order():
    record = build_record(facts(callbacks=(call(),), released_by="sam", released_at=EMAIL + timedelta(days=1), release_reason="the vendor confirmed by phone"))

    assert record.verdict.startswith("RELEASED after a callback by maya on 2026-12-10 to 5550100")
    assert "released by sam (2026-12-11): the vendor confirmed by phone" in record.verdict
    assert kinds(record) == ["email_received", "hold_proposed", "callback", "hold_released"]
    assert record.released


def test_a_hold_lifted_by_the_person_who_recorded_the_call_does_not_meet_the_rule_and_the_record_says_so():
    record = build_record(facts(callbacks=(call(by="maya"),), released_by="maya", released_at=EMAIL + timedelta(days=1), release_reason="done"))

    assert record.verdict.startswith("RELEASED BUT THE RECORD DOES NOT MEET THE RULE") and "a second person lifts it" in record.verdict


def test_a_hold_lifted_with_no_call_on_record_is_labelled_so():
    record = build_record(facts(released_by="sam", released_at=EMAIL + timedelta(days=1), release_reason="looked fine"))

    assert record.verdict.startswith("RELEASED WITHOUT A RECORDED CALLBACK") and "looked fine" in record.verdict


def test_a_vendor_who_said_it_did_not_ask_keeps_the_hold_open_and_the_record_says_it():
    record = build_record(facts(callbacks=(call(confirmed=False),)))

    assert record.verdict.startswith("OPEN.") and "did not ask for this change" in record.verdict
    assert any("did NOT ask for the change" in e.detail for e in record.events)


def test_a_phone_swapped_before_the_email_is_in_the_timeline_is_not_a_number_to_call_and_a_call_to_it_is_marked_as_not_counting():
    record = build_record(facts(contacts=(ORIGINAL, SWAPPED), callbacks=(call(phone="5559999"),)))

    assert "contact_replaced" in kinds(record) and record.numbers_on_file == ("5550100 (on file since the first load of vendors)",)
    [event] = [e for e in record.events if e.kind == "callback"]
    assert "this call does not count" in event.detail and "replaced another" in event.detail
    assert record.verdict.startswith("OPEN.") and "does not count" in record.verdict


def test_a_hold_for_a_duplicate_needs_no_call_and_has_no_email_in_its_record():
    record = build_record(facts(reason="likely_duplicate", mail_id=None, mail_received=None, mail_sender="", mail_risk=None, mail_flags=(), contacts=()))

    assert kinds(record) == ["hold_proposed"] and record.numbers_on_file == ()
    assert record.verdict.startswith("OPEN. Held as likely duplicate: no callback is needed")
    released = build_record(facts(reason="likely_duplicate", mail_id=None, released_by="Sam O'Neil", released_at=EMAIL, release_reason="A different Invoice", contacts=()))
    assert "Released by Sam O'Neil (2026-12-10): A different Invoice" in released.verdict, "names and the reason keep their case"


def test_a_fact_that_is_not_stored_says_not_stored_and_an_undated_event_comes_after_the_dated_ones():
    record = build_record(facts(proposed_at=None, mail_received=None, mail_sender="", mail_risk=None, released_by="sam", released_at=None, release_reason=None, callbacks=(call(),)))

    assert kinds(record) == ["callback", "email_received", "hold_proposed", "hold_released"], "the one dated event first, the others in the order they happened"
    assert NOT_STORED in evidence_text(record) and "released by sam (not stored): not stored" in record.verdict


def test_the_text_has_the_hold_the_verdict_the_numbers_and_every_event():
    text = evidence_text(build_record(facts(callbacks=(call(),))))

    assert text.splitlines()[0].startswith("Hold #7 on invoice INV-9 (ERP-9), vendor umbrella, 1240.00 EUR: bank details changed.")
    assert "Verdict: OPEN." in text and "Numbers a callback could go to (on file before the email): 5550100 (on file since the first load of vendors)" in text
    assert text.count("\n- ") == 3 and "| callback | maya |" in text


def test_an_open_hold_waits_at_the_step_the_release_gate_would_refuse_it_for():
    assert hold_stage(facts())[0] == "needs_call"
    assert hold_stage(facts(callbacks=(call(confirmed=False),)))[0] == "vendor_denied"
    assert hold_stage(facts(callbacks=(call(phone="5559999"),), contacts=(ORIGINAL,)))[0] == "call_does_not_count"
    stage, step = hold_stage(facts(callbacks=(call(by="maya"),)))
    assert stage == "ready_to_release" and "other than maya" in step


def test_a_call_to_a_number_swapped_in_just_before_the_email_does_not_move_the_hold_forward():
    stage, step = hold_stage(facts(callbacks=(call(phone="5559999"),), contacts=(ORIGINAL, SWAPPED)))

    assert stage == "call_does_not_count" and "replaced another" in step


def test_a_duplicate_hold_needs_no_call_and_a_later_confirmed_call_replaces_an_earlier_denial():
    assert hold_stage(facts(reason="likely_duplicate", mail_id=None, mail_received=None, contacts=()))[0] == "review"
    assert hold_stage(facts(callbacks=(call(confirmed=False), call(by="sam", at=EMAIL + timedelta(hours=5)))))[0] == "ready_to_release"
