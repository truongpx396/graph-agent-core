"""The callback, as the finance module takes it: contacts loaded from the ERP's vendor list, a person's call recorded, and the gate a release of a bank-details hold passes (docs/TOOL_PATTERNS.md 196).

What decides is `rules/callback.py` (pure). This is where it meets the stores: the hold that names an email, the vendor of its invoice, the vendor's contacts, and the email's arrival time from the
team mailbox. The model supplies an email reference, a number and what the vendor said; that a hold exists, whose it is, which numbers were on file before the email and whether the call counts are read
from the stores and decided here, never taken from the model.
"""
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.core.config import settings
from app.core.system_runs import valid_ref
from app.domains.finance.ports import (
    ContactImport,
    PendingAction,
    action_store,
    callback_store,
    ledger_store,
)
from app.domains.finance.rules.callback import (
    Callback,
    ChangeSequence,
    Contact,
    callback_numbers,
    callback_refusal,
    change_sequence,
    normalize_phone,
    release_refusal,
)
from app.domains.finance.rules.ledger_files import read_vendor_contacts
from app.ports.outbound import mail

NOTE_MAX = 300
_BANK_CHANGE = "bank_details_changed"


def min_age() -> timedelta:
    return timedelta(days=settings.finance_callback_min_age_days)


def change_window() -> timedelta:
    return timedelta(days=settings.finance_contact_change_window_days)


async def import_vendor_contacts(tenant: str, name: str, raw: bytes, now: datetime | None = None) -> ContactImport:
    """The phones and emails of a vendor file, added with the time they were first seen. Raises `LedgerFileError` (a `ValueError`) for a file with no vendor column."""
    contacts = read_vendor_contacts(name, raw)
    if not contacts:
        return ContactImport(added=0, changed=(), baseline=False)  # a vendor list of names only: nothing to store, and the store is not asked
    return await callback_store.get().import_contacts(tenant, contacts, now or datetime.now(UTC))


@dataclass(frozen=True)
class CallbackOutcome:
    status: Literal["recorded", "already_recorded", "refused"]
    why: str = ""
    callback_id: int | None = None
    vendor: str = ""
    invoices: tuple[str, ...] = ()  # the invoices whose holds this call is about


async def _holds_for(tenant: str, mail_id: str) -> list[PendingAction]:
    return [a for a in await action_store.get().open_actions(tenant, "hold_payment") if a.reason == _BANK_CHANGE and a.evidence == f"mail:{mail_id}"]


async def _vendor_of(tenant: str, invoice_id: str) -> str | None:
    return next((i.vendor for i in await ledger_store.get().invoices(tenant) if i.id == invoice_id), None)


async def _email_received(tenant: str, mail_id: str) -> datetime | None:
    item = await mail.mail_store.get().item(tenant, mail_id)
    return item.received_at if item is not None else None


async def record_callback(tenant: str, principal: str, mail_id: str, phone: str, note: str, tool_call_id: str, *, confirmed: bool) -> CallbackOutcome:
    """A person's record of a phone call about one email. It counts only when an open hold for changed bank details names that email and the number is one the vendor had on file before the email
    (and old enough: `rules/callback.py`). A call to a number from the email, or to one added after it, is refused here with the reason, so the person calls again on the right one."""
    ref = mail_id.strip()
    if not ref or not valid_ref(ref):
        return CallbackOutcome("refused", why="A callback is about one email, by the reference list_pending_actions printed beside the hold.")
    holds = await _holds_for(tenant, ref)
    if not holds:
        return CallbackOutcome("refused", why=f"No open hold for changed bank details names the email {ref}; list_pending_actions shows the holds that are open.")
    vendor = await _vendor_of(tenant, holds[0].invoice_id)
    if vendor is None:
        return CallbackOutcome("refused", why=f"The invoice {holds[0].invoice_id} is no longer in the ledger, so the vendor of this hold is not known.")
    refusal = callback_refusal(phone, await callback_store.get().contacts(tenant, vendor), await _email_received(tenant, ref), min_age(), change_window())
    if refusal is not None:
        return CallbackOutcome("refused", why=refusal)
    text = " ".join(note.split())
    if len(text) > NOTE_MAX:
        return CallbackOutcome("refused", why=f"The note is {len(text)} characters; keep it to {NOTE_MAX}.")
    number = normalize_phone(phone)
    store = callback_store.get()
    earlier = await store.callbacks(tenant, ref)
    if earlier and (earlier[-1].called_by, earlier[-1].phone, earlier[-1].confirmed) == (principal, number, confirmed):
        # Saying again what is already the latest word changes nothing; a "yes" after someone's "no" is a new word and is recorded (the latest call decides).
        return CallbackOutcome("already_recorded", callback_id=earlier[-1].id, vendor=vendor, invoices=tuple(h.invoice_id for h in holds))
    callback = Callback(number, principal, datetime.now(UTC), confirmed, text)
    callback_id, created = await store.record_callback(tenant, ref, vendor, callback, f"callback:{ref}:{tool_call_id}", tool_call_id)  # the call id is the key: a replayed call lands once
    return CallbackOutcome("recorded" if created else "already_recorded", callback_id=callback_id, vendor=vendor, invoices=tuple(h.invoice_id for h in holds))


async def release_gate(tenant: str, principal: str, holds: Sequence[PendingAction]) -> str | None:
    """Why a release of these holds must wait, or None. Only a hold for changed bank details needs a callback; a hold for a likely duplicate is lifted by the person who approves, as before."""
    for hold in holds:
        if hold.reason != _BANK_CHANGE:
            continue
        mail_id = mail_of(hold)
        if mail_id is None:
            return f"The hold on invoice {hold.invoice_id} has no email behind it, so there is nothing to confirm by phone."
        vendor = await _vendor_of(tenant, hold.invoice_id)
        if vendor is None:
            return f"The invoice {hold.invoice_id} is no longer in the ledger, so the vendor of this hold is not known."
        store = callback_store.get()
        calls = await store.callbacks(tenant, mail_id)
        refusal = release_refusal(
            callback=calls[-1] if calls else None,
            contacts=await store.contacts(tenant, vendor),
            email_received=await _email_received(tenant, mail_id),
            min_age=min_age(),
            window=change_window(),
            releaser=principal,
        )
        if refusal is not None:
            return refusal
    return None


def mail_of(hold: PendingAction) -> str | None:
    """The email a bank-details hold was proposed on (`mail:<id>` in its evidence), or None."""
    evidence = hold.evidence or ""
    return evidence.removeprefix("mail:") or None if evidence.startswith("mail:") else None


def _replaced(contacts: Iterable[Contact]) -> str:
    return ", ".join(f"{c.kind} {c.value} (added {c.first_seen.date()})" for c in contacts)


def describe_sequence(sequence: ChangeSequence) -> str:
    """For the person who has the hold in front of them: which contacts moved and what to do about it. Read from the vendor's own list; the numbers are the vendor's, never the email's."""
    parts = []
    if sequence.before:
        parts.append(
            f"CONTACT CHANGED BEFORE THIS BANK CHANGE: {_replaced(sequence.before)} replaced an earlier one in the {change_window().days} days before the email. "
            "Do not call it: call the number the vendor had before"
        )
    if sequence.after:
        parts.append(f"CONTACT CHANGED AFTER THE EMAIL ARRIVED: {_replaced(sequence.after)} replaced an earlier one. Do not call it: call the number the vendor had before the email")
    return "; ".join(parts)


def sequence_notice(sequence: ChangeSequence) -> str:
    """For the team channel: counts only, never a vendor's name or a number (as every finance notice is). The person who opens the hold sees which."""
    order = []
    if sequence.before:
        order.append(f"{len(sequence.before)} replaced shortly before the email")
    if sequence.after:
        order.append(f"{len(sequence.after)} replaced after it")
    return (
        f"A vendor's phone or email changed around a request to change its bank account ({', '.join(order)}). The invoice is held; the callback must go to the number the vendor had before. "
        "list_pending_actions shows which."
    )


async def bank_change_sequence(tenant: str, invoice_id: str, mail_id: str) -> ChangeSequence:
    """Whether the vendor's contacts moved around the email behind a bank-details hold, read from the contacts and the mailbox and never the model's."""
    vendor = await _vendor_of(tenant, invoice_id)
    if vendor is None:
        return ChangeSequence()
    return change_sequence(await callback_store.get().contacts(tenant, vendor), await _email_received(tenant, mail_id), change_window())


async def vendors_held_for_bank_change(tenant: str, vendors: Iterable[str]) -> tuple[str, ...]:
    """Of these vendors, the ones with an open hold for changed bank details: a vendor whose phone or email moves while such a hold is open is the second order of the sequence."""
    wanted = set(vendors)
    if not wanted:
        return ()
    by_invoice = {i.id: i.vendor for i in await ledger_store.get().invoices(tenant)}
    holds = await action_store.get().open_actions(tenant, "hold_payment")
    return tuple(sorted({v for h in holds if h.reason == _BANK_CHANGE and (v := by_invoice.get(h.invoice_id)) in wanted and v is not None}))


def _describe(contact: Contact) -> str:
    return f"{contact.value} ({'first load' if contact.baseline else 'added ' + str(contact.first_seen.date())})"


NUMBERS_LABEL = "callback numbers (on file before the email)"


def _numbers(contacts: Sequence[Contact], received: datetime | None) -> str:
    """The numbers a person may phone to confirm a bank change, or why there are none. One wording for the pending list and for the hold's own answer."""
    numbers = callback_numbers(contacts, received, min_age(), change_window())
    return ", ".join(_describe(c) for c in numbers) if numbers else "none, so this cannot be confirmed by phone yet"


async def bank_change_numbers(tenant: str, invoice_id: str, mail_id: str) -> str:
    """The numbers to call for a bank-details hold just recorded, from the vendor's own list; empty when the invoice has no vendor. A hold's answer used to say only "call the number the vendor had
    before": a person who reads it needs the number, and `list_pending_actions` ran before the hold existed, so the agent never had it to say (found walking the demo live)."""
    vendor = await _vendor_of(tenant, invoice_id)
    if vendor is None:
        return ""
    store = callback_store.get()
    return f"{NUMBERS_LABEL.capitalize()}: {_numbers(await store.contacts(tenant, vendor), await _email_received(tenant, mail_id))}"


async def hold_notes(tenant: str, holds: Sequence[PendingAction]) -> dict[int, str]:
    """For each open hold for changed bank details, what a person needs to act on it: who to call and where it stands. Read from the stores, never the model's; the numbers are the vendor's, from the
    ERP's own list. `hold id -> text`."""
    notes: dict[int, str] = {}
    for hold in holds:
        mail_id = mail_of(hold)
        if hold.reason != _BANK_CHANGE or mail_id is None:
            continue
        vendor = await _vendor_of(tenant, hold.invoice_id)
        if vendor is None:
            continue
        store = callback_store.get()
        contacts, received = await store.contacts(tenant, vendor), await _email_received(tenant, mail_id)
        calls = await store.callbacks(tenant, mail_id)
        parts = [f"{NUMBERS_LABEL}: {_numbers(contacts, received)}"]
        sequence = change_sequence(contacts, received, change_window())
        if sequence.found:
            parts.insert(0, describe_sequence(sequence))
        if calls:
            last = calls[-1]
            parts.append(f"latest callback: {'confirmed' if last.confirmed else 'NOT confirmed'} by {last.called_by} on {last.called_at.date()} to {last.phone}")
        else:
            parts.append("no callback recorded")
        notes[hold.id] = "; ".join(parts)
    return notes
