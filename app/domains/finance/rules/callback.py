"""The callback rule: what lets a hold for changed bank details be lifted (docs/TOOL_PATTERNS.md 196). Standard library only.

A vendor's email that says "pay this other account" is the most common way a firm is robbed, and the one check that stops it is a phone call to a number the firm already had, never one from the
email. Insurers make that call a condition of paying a claim, so it is not enough to say it happened: this decides, in code, whether a recorded call counts.

- A number counts only if it was on file BEFORE the email arrived. A number from the email, or added after it, proves nothing.
- A number added to the vendor's record after the first load (a change, or a new vendor) must also have been there for `min_age` before the email: changing a vendor's phone and then asking to change its
  bank account is the same attack in two steps. The first load of a tenant's vendors (`baseline`) is trusted as it is: nothing earlier exists to compare it with.
- A number that REPLACED another one shortly before the email (the vendor had a phone, then got a different one inside the change window) cannot confirm it either, even when it is older than `min_age`:
  the attacker who swaps the phone and waits a week gets a callback that rings him. The call goes to the number the vendor had before. A contact added after the email is the same attack the other way
  round, and is reported (`change_sequence`), never trusted.
- The latest call decides: a vendor who says it did not ask for the change ends the matter, whatever was said before.
- The person who records the call is not the person who lifts the hold: two people, each in their own signed-in conversation.

No store, no clock and no model here: the same decision runs in a tool, a job and a test.
"""
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

PHONE = "phone"
EMAIL = "email"


@dataclass(frozen=True)
class Contact:
    kind: str  # `phone` or `email`
    value: str  # as `normalize_phone` or `normalize_email` wrote it
    first_seen: datetime  # when a vendor file first listed it
    baseline: bool = False  # it came with the tenant's first load of vendors


@dataclass(frozen=True)
class Callback:
    phone: str
    called_by: str
    called_at: datetime
    confirmed: bool  # the vendor said it asked for the change
    note: str = ""  # what the person says the vendor said, in their words; kept with the record, decides nothing
    id: int = 0  # the store's number for it; 0 before it is stored


def normalize_phone(raw: str) -> str:
    """Digits, and a leading `+`: `+1 (555) 010-0100` and `1 555 010 0100` are one number. A value with fewer than 5 digits is not a number (empty string)."""
    text = raw.strip()
    digits = re.sub(r"\D", "", text)
    if len(digits) < 5:
        return ""
    return ("+" if text.startswith("+") else "") + digits


def normalize_email(raw: str) -> str:
    text = raw.strip().casefold()
    return text if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", text) else ""


def _eligible(contact: Contact, email_received: datetime, min_age: timedelta) -> bool:
    if contact.first_seen >= email_received:
        return False
    return contact.baseline or contact.first_seen <= email_received - min_age


def callback_numbers(contacts: Sequence[Contact], email_received: datetime | None, min_age: timedelta, window: timedelta) -> list[Contact]:
    """The numbers a callback may go to: on file before the email, old enough unless they came with the first load, and not a number that replaced another inside `window` before the email.
    Without the email's time there are none."""
    if email_received is None:
        return []
    swapped = change_sequence(contacts, email_received, window).before
    return sorted((c for c in contacts if c.kind == PHONE and _eligible(c, email_received, min_age) and c not in swapped), key=lambda c: (c.first_seen, c.value))


@dataclass(frozen=True)
class ChangeSequence:
    """A vendor's phone or email replaced around the time of a request to change its bank account: the first two steps of the usual fraud, in either order. `before`: replaced within the window
    before the email, so the callback number may be the attacker's. `after`: replaced once the email had arrived, so the number a person is about to call may be the attacker's."""

    before: tuple[Contact, ...] = ()
    after: tuple[Contact, ...] = ()

    @property
    def found(self) -> bool:
        return bool(self.before or self.after)


def _replacements(contacts: Sequence[Contact]) -> list[Contact]:
    """The contacts that came in after another of the same kind and not with the first load: a phone or an email that moved. A vendor's first number, or a new vendor's, is not a replacement."""
    return [c for c in contacts if not c.baseline and any(o.kind == c.kind and o.first_seen < c.first_seen for o in contacts)]


def change_sequence(contacts: Sequence[Contact], email_received: datetime | None, window: timedelta) -> ChangeSequence:
    """Which of a vendor's contacts were replaced within `window` before the email, and which after it. Without the email's time nothing can be ordered, so nothing is found."""
    if email_received is None:
        return ChangeSequence()
    moved = _replacements(contacts)
    return ChangeSequence(
        before=tuple(c for c in moved if email_received - window <= c.first_seen < email_received),
        after=tuple(c for c in moved if c.first_seen >= email_received),
    )


def callback_refusal(phone: str, contacts: Sequence[Contact], email_received: datetime | None, min_age: timedelta, window: timedelta) -> str | None:
    """None when a call to `phone` may be recorded for an email received at `email_received`; else why not, in words a person can act on."""
    number = normalize_phone(phone)
    if not number:
        return "That is not a phone number."
    if email_received is None:
        return "The email's arrival time is not known, so there is no way to tell which numbers were on file before it."
    known = [c for c in contacts if c.kind == PHONE and c.value == number]
    if not known:
        return "That number is not one the vendor has on file. A callback goes to a number the books already held, never to one from the email."
    if not any(_eligible(c, email_received, min_age) for c in known):
        newest = max(known, key=lambda c: c.first_seen)
        if newest.first_seen >= email_received:
            return f"That number was added on {newest.first_seen.date()}, after the email arrived: it cannot confirm the email."
        return f"That number was added on {newest.first_seen.date()}, less than {min_age.days} day(s) before the email, and not with the first load of vendors: it is too new to confirm a change."
    swapped = change_sequence(contacts, email_received, window).before
    if all(c in swapped for c in known if _eligible(c, email_received, min_age)):
        newest = max(known, key=lambda c: c.first_seen)
        return (
            f"That number replaced another on {newest.first_seen.date()}, within {window.days} day(s) before the email: a number swapped in just before a bank change cannot confirm it. "
            "Call the number the vendor had before."
        )
    return None


def release_refusal(
    *, callback: Callback | None, contacts: Sequence[Contact], email_received: datetime | None, min_age: timedelta, window: timedelta, releaser: str
) -> str | None:
    """None when a hold for changed bank details may be lifted by `releaser`; else why not. `callback` is the latest call recorded for the email."""
    if callback is None:
        return "No callback is recorded for this hold. Phone the vendor on a number it had on file before the email, then record the call (record_callback)."
    if not callback.confirmed:
        return f"The latest callback ({callback.called_at.date()}, by {callback.called_by}) says the vendor did not ask for this change: the hold stays."
    problem = callback_refusal(callback.phone, contacts, email_received, min_age, window)
    if problem is not None:
        return f"The recorded callback does not count: {problem}"
    if callback.called_by == releaser:
        return f"The callback was recorded by {releaser}, who is also lifting the hold: a second person lifts it."
    return None
