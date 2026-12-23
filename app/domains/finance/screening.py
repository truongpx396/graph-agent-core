"""The payment-batch screen's use cases (docs/TOOL_PATTERNS.md 190), published through `usecases.py` like the rest of the module.

`screen_lines` is the one place a batch and the ledger meet: it reads the tenant's vendors, invoices, bank lines, open holds and known accounts through the ports and hands them to the
pure rules (`app/domains/finance/rules/payment_screen.py`). It writes nothing. What a person keeps for it is written by the other functions here: a submitted batch, an account a vendor was paid on,
an account a person confirmed with the vendor. None is a tool the model has, and `record_paid` runs only for a batch that is safe at that moment, so an account slipped into a batch that
failed a check never becomes "the one this vendor is always paid on".
"""
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.domains.finance.ports import (
    StoredBatch,
    action_store,
    ledger_store,
    payment_screen_store,
)
from app.domains.finance.rules.payment_files import parse_batch
from app.domains.finance.rules.payment_screen import (
    BatchLine,
    BatchVerdict,
    Hold,
    KnownAccount,
    batch_digest,
    normalize_account,
    screen_batch,
)
from app.domains.finance.rules.reconciliation import (
    VendorDirectory,
    invoice_states,
    reconcile,
)


async def screen_lines(tenant: str, lines: Sequence[BatchLine], unread: Sequence[tuple[str, str]]) -> BatchVerdict:
    store = ledger_store.get()
    vendors = VendorDirectory(await store.vendor_names(tenant))
    invoices = await store.invoices(tenant)
    span = await store.bank_line_span(tenant)
    decided = reconcile(await store.bank_lines(tenant, span[1]), invoices, vendors) if span else []  # every line there is: what is still owed is what is owed now
    holds = {a.invoice_id: Hold(a.reason, a.evidence) for a in await action_store.get().open_actions(tenant, "hold_payment")}
    accounts = await payment_screen_store.get().known_accounts(tenant)
    return screen_batch(lines, unread, vendors, invoices, invoice_states(decided, invoices), holds, accounts)


async def screen_file(tenant: str, name: str, raw: bytes) -> tuple[list[BatchLine], BatchVerdict]:
    """Reads a file and screens it. Raises `BatchFileError` for a file that cannot be read as a payment batch at all."""
    lines, unread = parse_batch(name, raw)
    return lines, await screen_lines(tenant, lines, unread)


@dataclass(frozen=True)
class Submitted:
    batch: StoredBatch
    verdict: BatchVerdict
    new: bool  # False: this exact file was submitted before and nothing was written


async def submit_batch(tenant: str, principal: str, name: str, raw: bytes) -> Submitted:
    """Keeps a batch for the team under its digest, so a system run can read it without ever being handed a file, and screens it."""
    lines, unread = parse_batch(name, raw)
    stored = StoredBatch(batch_digest(lines), principal, None, tuple(lines), tuple(unread))
    new = await payment_screen_store.get().record_batch(tenant, stored)
    return Submitted(stored, await screen_lines(tenant, lines, unread), new)


async def screen_stored(tenant: str, batch_id: str) -> tuple[StoredBatch, BatchVerdict] | None:
    stored = await payment_screen_store.get().batch(tenant, batch_id)
    if stored is None:
        return None
    return stored, await screen_lines(tenant, stored.lines, stored.unread)


async def import_vendor_accounts(tenant: str, rows: Sequence[tuple[str, str, date | None]]) -> tuple[int, list[str]]:
    """`(added, refused)`: a row naming a vendor the books do not have is refused with its reason, never created, so a typo cannot start a vendor."""
    known = set(await ledger_store.get().vendor_names(tenant))
    accepted = [(v, normalize_account(a), d) for v, a, d in rows if v in known and normalize_account(a)]
    refused = [f"{v}: " + ("not a vendor in the books" if v not in known else "no account") for v, a, _ in rows if v not in known or not normalize_account(a)]
    return (await payment_screen_store.get().import_accounts(tenant, accepted) if accepted else 0), refused


async def list_accounts(tenant: str) -> list[tuple[str, KnownAccount]]:
    """Every account on file for the tenant, by vendor: what `accounts list` prints."""
    return [(vendor, known) for vendor, accounts in sorted((await payment_screen_store.get().known_accounts(tenant)).items()) for known in accounts]


async def verify_vendor_account(tenant: str, vendor: str, account: str, verified_by: str, on: date) -> bool:
    """A person confirmed `account` with `vendor` by phone, on a number the books already held. Raises `ValueError` for a vendor the books do not have."""
    if vendor not in await ledger_store.get().vendor_names(tenant):
        raise ValueError(f"{vendor!r} is not a vendor in the books")
    normalized = normalize_account(account)
    if not normalized:
        raise ValueError("the account is empty")
    return await payment_screen_store.get().verify_account(tenant, vendor, normalized, verified_by, on)


async def record_paid(tenant: str, name: str, raw: bytes, on: date) -> int:
    """Remembers, as paid on `on`, the account of every line of a batch that is SAFE right now; a batch that is not safe records nothing and raises `ValueError`.

    The point is what "last paid" means: the account a vendor was paid on through a batch that passed every check. An account that is only ever in flagged batches is never the baseline."""
    lines, verdict = await screen_file(tenant, name, raw)
    if not verdict.safe:
        raise ValueError(f"the batch is not safe ({verdict.count_unsafe()} line(s) need a person, {len(verdict.unread)} row(s) unread): nothing was recorded")
    rows = [(v.vendor, normalize_account(ln.account), on) for ln, v in zip(lines, verdict.lines, strict=True) if v.vendor]
    return await payment_screen_store.get().import_accounts(tenant, rows)
