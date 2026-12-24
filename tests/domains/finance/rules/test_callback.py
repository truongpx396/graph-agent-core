"""The callback rule (app/domains/finance/rules/callback.py): which numbers a callback may go to, and when a recorded call lets a hold for changed bank details be lifted.

Pure, no store and no clock: the email arrives at EMAIL and every number's age is read against it."""
from datetime import UTC, datetime, timedelta

import pytest

from app.domains.finance.rules.callback import (
    Callback,
    ChangeSequence,
    Contact,
    callback_numbers,
    callback_refusal,
    change_sequence,
    normalize_email,
    normalize_phone,
    release_refusal,
)

EMAIL = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
WEEK = timedelta(days=7)
MONTH = timedelta(days=30)
LONG_AGO = datetime(2026, 9, 1, tzinfo=UTC)

ORIGINAL = Contact("phone", "5550100", LONG_AGO, baseline=True)
CHANGED_LAST_WEEK = Contact("phone", "5559999", EMAIL - timedelta(days=2))
CHANGED_MONTHS_AGO = Contact("phone", "5550123", EMAIL - timedelta(days=40))
ADDED_AFTER = Contact("phone", "5558888", EMAIL + timedelta(hours=1))
SWAPPED_TEN_DAYS_BEFORE = Contact("phone", "5557777", EMAIL - timedelta(days=10))  # older than a week, so old enough: the swap that waited
ALL = [ORIGINAL, CHANGED_LAST_WEEK, CHANGED_MONTHS_AGO, ADDED_AFTER, Contact("email", "ap@acme.example", LONG_AGO, baseline=True)]


def call(phone="5550100", by="maya", confirmed=True, at=EMAIL + timedelta(hours=3)) -> Callback:
    return Callback(phone, by, at, confirmed)


@pytest.mark.parametrize(
    ("raw", "number"),
    [("555-0100", "5550100"), ("+1 (555) 010-0100", "+15550100100"), ("1 555 010 0100", "15550100100"), ("  ", ""), ("12", ""), ("call us", "")],
)
def test_a_phone_number_is_its_digits_and_a_leading_plus_and_a_few_digits_are_not_a_number(raw, number):
    assert normalize_phone(raw) == number


@pytest.mark.parametrize(("raw", "email"), [(" AP@Acme.Example ", "ap@acme.example"), ("not an email", ""), ("a@b", "")])
def test_an_email_is_lower_case_and_must_look_like_one(raw, email):
    assert normalize_email(raw) == email


def test_only_numbers_on_file_before_the_email_and_old_enough_may_be_called():
    numbers = callback_numbers(ALL, EMAIL, WEEK, MONTH)

    assert [c.value for c in numbers] == ["5550100", "5550123"], "the first load, and one that is more than a week older than the email"
    assert "5559999" not in [c.value for c in numbers], "changed two days before the email: the attack in two steps"
    assert "5558888" not in [c.value for c in numbers], "added after the email"


def test_without_the_emails_time_no_number_may_be_called():
    assert callback_numbers(ALL, None, WEEK, MONTH) == []


def test_a_minimum_age_of_zero_trusts_anything_on_file_before_the_email_except_a_number_that_replaced_another_just_before_it():
    assert [c.value for c in callback_numbers(ALL, EMAIL, timedelta(0), MONTH)] == ["5550100", "5550123"], "5559999 replaced a number two days before: age is not the only test"
    assert [c.value for c in callback_numbers(ALL, EMAIL, timedelta(0), timedelta(days=1))] == ["5550100", "5550123", "5559999"], "inside no window it is just an older number"


def test_a_phone_or_email_replaced_shortly_before_the_request_is_a_change_sequence_and_the_first_load_never_is():
    sequence = change_sequence([*ALL, Contact("email", "new@acme.example", EMAIL - timedelta(days=3))], EMAIL, MONTH)

    assert [(c.kind, c.value) for c in sequence.before] == [("phone", "5559999"), ("email", "new@acme.example")]
    assert [c.value for c in sequence.after] == ["5558888"], "a number added after the email is the same attack the other way round"
    assert sequence.found
    assert change_sequence(ALL, None, MONTH) == ChangeSequence(), "without the email's time nothing can be put in order"


def test_a_contact_replaced_long_before_the_email_is_not_part_of_the_sequence():
    assert CHANGED_MONTHS_AGO not in change_sequence(ALL, EMAIL, MONTH).before
    assert CHANGED_MONTHS_AGO in change_sequence(ALL, EMAIL, timedelta(days=60)).before, "the window is the operator's to set"


def test_a_vendors_first_number_after_the_first_load_is_not_a_replacement_because_nothing_was_replaced():
    new_vendor = [Contact("phone", "5551234", EMAIL - timedelta(days=3))]
    first_email_for_old_vendor = [ORIGINAL, Contact("email", "ap@acme.example", EMAIL - timedelta(days=3))]

    assert not change_sequence(new_vendor, EMAIL, MONTH).found, "a new vendor's only number is not a swap"
    assert not change_sequence(first_email_for_old_vendor, EMAIL, MONTH).found, "a phone is not replaced by an email: the kinds are compared apart"


def test_a_number_swapped_in_and_left_for_longer_than_the_minimum_age_still_cannot_be_called():
    """The hole the age rule alone left open: swap the phone, wait eight days, then ask for the bank change."""
    contacts = [ORIGINAL, SWAPPED_TEN_DAYS_BEFORE]

    assert [c.value for c in callback_numbers(contacts, EMAIL, WEEK, MONTH)] == ["5550100"], "only the number the vendor had before"
    refusal = callback_refusal("5557777", contacts, EMAIL, WEEK, MONTH) or ""
    assert "replaced another" in refusal and "Call the number the vendor had before" in refusal
    assert callback_refusal("5550100", contacts, EMAIL, WEEK, MONTH) is None
    assert callback_refusal("5557777", contacts, EMAIL, WEEK, timedelta(days=5)) is None, "a swap older than the window no longer counts: the window is the line"


def test_a_confirmed_call_to_the_swapped_number_does_not_lift_the_hold_and_one_to_the_old_number_does():
    contacts = [ORIGINAL, SWAPPED_TEN_DAYS_BEFORE]

    assert "does not count" in (release(call(phone="5557777"), contacts=contacts) or "")
    assert release(call(phone="5550100"), contacts=contacts) is None


@pytest.mark.parametrize(
    ("phone", "reason"),
    [
        ("5550100", None),
        ("555-0100", None),
        ("5550777", "not one the vendor has on file"),
        ("5559999", "less than 7 day(s) before the email"),
        ("5558888", "after the email arrived"),
        ("no", "not a phone number"),
    ],
)
def test_a_callback_is_recorded_only_to_a_number_the_books_held_before_the_email(phone, reason):
    refusal = callback_refusal(phone, ALL, EMAIL, WEEK, MONTH)

    assert (refusal is None) if reason is None else (reason in (refusal or ""))


def test_a_callback_cannot_be_recorded_when_the_emails_time_is_not_known():
    assert "arrival time" in (callback_refusal("5550100", ALL, None, WEEK, MONTH) or "")


def release(callback, **over) -> str | None:
    args = {"callback": callback, "contacts": ALL, "email_received": EMAIL, "min_age": WEEK, "window": MONTH, "releaser": "sam", **over}
    return release_refusal(**args)


def test_a_hold_is_lifted_after_a_confirmed_call_to_a_number_on_file_by_another_person():
    assert release(call()) is None


def test_no_call_recorded_is_refused_and_says_what_to_do():
    assert "record_callback" in (release(None) or "")


def test_a_vendor_who_says_it_did_not_ask_ends_the_matter():
    refusal = release(call(confirmed=False))

    assert "did not ask for this change" in (refusal or "") and "maya" in (refusal or "")


def test_a_call_to_a_number_that_does_not_count_does_not_release_even_if_it_was_confirmed():
    assert "does not count" in (release(call(phone="5559999")) or "")
    assert "does not count" in (release(call(phone="5550777")) or "")


def test_the_person_who_recorded_the_call_cannot_also_lift_the_hold():
    refusal = release(call(by="sam"))

    assert "second person" in (refusal or "")


def test_the_decision_is_the_same_every_time_it_is_asked():
    assert [release(call()) for _ in range(3)] == [None, None, None]
