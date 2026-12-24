"""The evidence record of a hold: what an insurer or a client asks for after a bank-change email (docs/TOOL_PATTERNS.md 196). Standard library and the callback rule only.

A hold that stopped a fraud, or one that was lifted and later questioned, is worth what can be shown about it: when the email arrived, which numbers the firm already had and since when, whether a
contact was replaced around it, who phoned which number and what the vendor said, and who lifted the hold and why. This puts the stores' facts in order and says, by the same rule that gates the
release, whether the record meets it. Nothing is invented here and nothing is read from a model: every field is a stored fact, and a field that is not stored says so.

No store, no clock and no model: the same record comes out in a tool, a page, a CSV and a test.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from app.domains.finance.rules.callback import (
    Callback,
    Contact,
    callback_numbers,
    callback_refusal,
    change_sequence,
    release_refusal,
)

BANK_CHANGE = "bank_details_changed"
NOT_STORED = "not stored"


@dataclass(frozen=True)
class EvidenceFacts:
    """Everything one hold's record is made of, as the stores gave it. `mail_*` are empty for a hold with no email behind it (a likely duplicate)."""

    hold_id: int
    invoice_id: str
    invoice_number: str
    vendor: str
    amount: Decimal
    currency: str
    reason: str
    proposed_by: str
    proposed_at: datetime | None
    released_by: str | None = None
    released_at: datetime | None = None
    release_reason: str | None = None
    mail_id: str | None = None
    mail_received: datetime | None = None
    mail_sender: str = ""
    mail_risk: str | None = None
    mail_flags: tuple[str, ...] = ()
    contacts: tuple[Contact, ...] = ()
    callbacks: tuple[Callback, ...] = ()  # oldest first
    min_age: timedelta = timedelta(days=7)
    window: timedelta = timedelta(days=30)


@dataclass(frozen=True)
class Event:
    when: datetime | None
    kind: str  # email_received, contact_replaced, hold_proposed, callback, hold_released
    by: str
    detail: str


@dataclass(frozen=True)
class EvidenceRecord:
    facts: EvidenceFacts
    events: tuple[Event, ...] = field(default=())  # oldest first; an undated one after the dated ones
    numbers_on_file: tuple[str, ...] = ()  # the numbers a callback could go to, each with since when
    verdict: str = ""

    @property
    def released(self) -> bool:
        return self.facts.released_by is not None


def _day(at: datetime | None) -> str:
    return at.date().isoformat() if at is not None else NOT_STORED


def _since(contact: Contact | None) -> str:
    if contact is None:
        return "not on file"
    return "on file since the first load of vendors" if contact.baseline else f"on file since {_day(contact.first_seen)}"


def _contact_of(facts: EvidenceFacts, phone: str) -> Contact | None:
    return max((c for c in facts.contacts if c.kind == "phone" and c.value == phone), key=lambda c: c.first_seen, default=None)


def _callback_event(facts: EvidenceFacts, call: Callback) -> Event:
    refusal = callback_refusal(call.phone, facts.contacts, facts.mail_received, facts.min_age, facts.window)
    said = "the vendor confirmed it asked for the change" if call.confirmed else "the vendor said it did NOT ask for the change"
    counts = "counts" if refusal is None else f"does not count: {refusal}"
    note = f"; note: {call.note}" if call.note else ""
    return Event(call.called_at, "callback", call.called_by, f"phoned {call.phone} ({_since(_contact_of(facts, call.phone))}): {said}; this call {counts}{note}")


def _upper_first(text: str) -> str:
    """Only the first letter: `str.capitalize` would lower-case a person's name and the reason typed after it."""
    return text[:1].upper() + text[1:]


def _release_line(facts: EvidenceFacts) -> str:
    return f"released by {facts.released_by} ({_day(facts.released_at)}): {facts.release_reason or NOT_STORED}"


def _verdict(facts: EvidenceFacts) -> str:
    released = facts.released_by is not None
    if facts.reason != BANK_CHANGE:
        held = f"Held as {facts.reason.replace('_', ' ')}: no callback is needed, the person who approves the release is the check."
        return f"{held} {_upper_first(_release_line(facts))}." if released else f"OPEN. {held}"
    if not facts.callbacks:
        return (
            f"RELEASED WITHOUT A RECORDED CALLBACK: {_release_line(facts)}."
            if released
            else "OPEN. No callback is recorded: the hold stays until a confirmed call to a number on file before the email is recorded and a second person lifts it."
        )
    last = facts.callbacks[-1]
    refusal = release_refusal(
        callback=last, contacts=facts.contacts, email_received=facts.mail_received, min_age=facts.min_age, window=facts.window, releaser=facts.released_by or ""
    )
    call = f"a callback by {last.called_by} on {_day(last.called_at)} to {last.phone} ({_since(_contact_of(facts, last.phone))})"
    if released:
        return f"RELEASED after {call}: {_release_line(facts)}." if refusal is None else f"RELEASED BUT THE RECORD DOES NOT MEET THE RULE: {refusal} ({_release_line(facts)})."
    return f"OPEN. {_upper_first(call)} would let another person lift the hold." if refusal is None else f"OPEN. {refusal}"


def hold_stage(facts: EvidenceFacts) -> tuple[str, str]:
    """Where an OPEN hold stands and what a person does next: `(stage, next step)`. The stage is one of `review` (a likely duplicate: no call is needed, the person who lifts it is the check),
    `needs_call`, `vendor_denied`, `call_does_not_count` and `ready_to_release`. It is the release gate's own reading (`release_refusal`) of the same facts, asked of nobody in particular, so what
    a page says a hold waits for is what lifting it would be refused for."""
    if facts.reason != BANK_CHANGE:
        return "review", "Check the invoice against its twin, then lift the hold if it is not a duplicate. No call is needed."
    if not facts.callbacks:
        return "needs_call", "Phone the vendor on a number it had on file before the email, then record the call."
    last = facts.callbacks[-1]
    if not last.confirmed:
        return "vendor_denied", f"The vendor told {last.called_by} it did not ask for the change: the hold stays and the email is a likely fraud."
    refusal = release_refusal(callback=last, contacts=facts.contacts, email_received=facts.mail_received, min_age=facts.min_age, window=facts.window, releaser="")
    if refusal is not None:
        return "call_does_not_count", refusal
    return "ready_to_release", f"The call counts. A person other than {last.called_by} may lift the hold."


def build_record(facts: EvidenceFacts) -> EvidenceRecord:
    """The hold's timeline, oldest first, and its verdict. A replaced contact is listed only when it moved within the window before the email or after it (`change_sequence`)."""
    events: list[Event] = []
    if facts.mail_id is not None:
        flags = ", ".join(facts.mail_flags) or "none"
        events.append(
            Event(
                facts.mail_received,
                "email_received",
                facts.mail_sender or NOT_STORED,
                f"email {facts.mail_id} arrived; checks: risk {facts.mail_risk or NOT_STORED}, flags {flags}",
            )
        )
        sequence = change_sequence(list(facts.contacts), facts.mail_received, facts.window)
        events += [Event(c.first_seen, "contact_replaced", "vendor list load", f"{c.kind} {c.value} replaced an earlier one, before the email") for c in sequence.before]
        events += [Event(c.first_seen, "contact_replaced", "vendor list load", f"{c.kind} {c.value} replaced an earlier one, after the email") for c in sequence.after]
    events.append(Event(facts.proposed_at, "hold_proposed", facts.proposed_by, f"hold proposed on invoice {facts.invoice_number or facts.invoice_id}: {facts.reason.replace('_', ' ')}"))
    events += [_callback_event(facts, call) for call in facts.callbacks]
    if facts.released_by is not None:
        events.append(Event(facts.released_at, "hold_released", facts.released_by, facts.release_reason or NOT_STORED))
    ordered = sorted(enumerate(events), key=lambda pair: (pair[1].when is None, pair[1].when or datetime.min, pair[0]))
    numbers = tuple(f"{c.value} ({_since(c)})" for c in callback_numbers(list(facts.contacts), facts.mail_received, facts.min_age, facts.window)) if facts.reason == BANK_CHANGE else ()
    return EvidenceRecord(facts, tuple(e for _, e in ordered), numbers, _verdict(facts))


def evidence_text(record: EvidenceRecord) -> str:
    """The record as plain lines: the header facts, the numbers a call could have gone to, the timeline and the verdict."""
    f = record.facts
    lines = [
        f"Hold #{f.hold_id} on invoice {f.invoice_number or f.invoice_id} ({f.invoice_id}), vendor {f.vendor or NOT_STORED}, {f.amount} {f.currency}: {f.reason.replace('_', ' ')}.",
        f"Verdict: {record.verdict}",
    ]
    if f.reason == BANK_CHANGE:
        lines.append("Numbers a callback could go to (on file before the email): " + ("; ".join(record.numbers_on_file) if record.numbers_on_file else "none"))
    lines.append("Timeline (UTC):")
    lines += [f"- {e.when.isoformat(timespec='seconds') if e.when else NOT_STORED} | {e.kind} | {e.by} | {e.detail}" for e in record.events]
    return "\n".join(lines)
