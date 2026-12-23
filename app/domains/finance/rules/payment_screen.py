"""Screening a payment batch before it goes to the bank (docs/TOOL_PATTERNS.md 190): the part of the payment run an agent must never decide by itself.

A line of the batch is checked against the books, one line at a time, by rules a person can read: is its invoice held, already paid or smaller than the payment; is its payee a
vendor we know; is the account the one this vendor was last paid on. Every finding carries the sentence that says why, and the batch is `safe` only when every line is `clean`
(nothing read wrongly, nothing flagged), so a batch with one doubtful line is a batch a person looks at.

Pure, like `reconciliation.py`: standard library and that module only, no store, no clock, no model. It reads nothing and writes nothing; the caller hands it the ledger's facts.
"""
import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.domains.finance.rules.reconciliation import (
    Invoice,
    VendorDirectory,
    invoice_ref,
    invoices_by_key,
    locate_invoice,
    memo_invoice_refs,
    ref_text,
)


class Status(StrEnum):
    CLEAN = "clean"
    REVIEW = "review"  # a person confirms it
    BLOCKED = "blocked"  # not to be sent as it is


class Finding(StrEnum):
    HELD = "held"
    ALREADY_PAID = "already_paid"
    OVER_OWED = "over_owed"
    UNKNOWN_PAYEE = "unknown_payee"
    NOT_THIS_VENDORS = "not_this_vendors"
    UNKNOWN_INVOICE = "unknown_invoice"
    NO_INVOICE = "no_invoice"
    TWICE_IN_BATCH = "twice_in_batch"
    BAD_ACCOUNT = "bad_account"
    ACCOUNT_CHANGED = "account_changed"
    ACCOUNT_NOT_ON_FILE = "account_not_on_file"
    ACCOUNT_USED_BEFORE = "account_used_before"
    PAYEE_NAME_CLOSE = "payee_name_close"


SEVERITY: Mapping[Finding, Status] = {
    Finding.HELD: Status.BLOCKED,
    Finding.ALREADY_PAID: Status.BLOCKED,
    Finding.OVER_OWED: Status.BLOCKED,
    Finding.UNKNOWN_PAYEE: Status.BLOCKED,
    Finding.NOT_THIS_VENDORS: Status.BLOCKED,
    Finding.UNKNOWN_INVOICE: Status.BLOCKED,
    Finding.TWICE_IN_BATCH: Status.BLOCKED,
    Finding.BAD_ACCOUNT: Status.BLOCKED,
    Finding.ACCOUNT_CHANGED: Status.BLOCKED,
    Finding.NO_INVOICE: Status.REVIEW,
    Finding.ACCOUNT_NOT_ON_FILE: Status.REVIEW,
    Finding.ACCOUNT_USED_BEFORE: Status.REVIEW,
    Finding.PAYEE_NAME_CLOSE: Status.REVIEW,
}


@dataclass(frozen=True)
class BatchLine:
    n: int  # 1-based position in the file: what a person finds the line by
    payee: str
    account: str  # as the file wrote it
    amount: Decimal
    currency: str
    reference: str  # the remittance text the payee will see
    invoice: str = ""  # an invoice number the file gave in its own field, when it has one
    invoice_id: str = ""  # the ERP's own id, for a line the payment run built: unlike a number it names one invoice (two bills may share a number, as a bill entered twice does)


@dataclass(frozen=True)
class KnownAccount:
    account: str  # normalized (`normalize_account`)
    last_paid: date | None  # the last day a safe batch paid this vendor on it
    verified_on: date | None  # the day a person confirmed it with the vendor, by a number the books already held


@dataclass(frozen=True)
class Hold:
    reason: str
    evidence: str | None


@dataclass(frozen=True)
class LineVerdict:
    n: int
    status: Status
    findings: tuple[tuple[Finding, str], ...]
    vendor: str | None
    invoice_ids: tuple[str, ...]


@dataclass(frozen=True)
class BatchVerdict:
    lines: tuple[LineVerdict, ...]
    unread: tuple[tuple[str, str], ...]  # (row, why): a row the file had and the reader could not use
    digest: str  # what this verdict is about: a changed file is a different batch

    @property
    def safe(self) -> bool:
        """Every line clean, and nothing in the file left unread: a row nobody could read is a payment nobody screened."""
        return bool(self.lines) and not self.unread and all(v.status is Status.CLEAN for v in self.lines)

    def count(self, status: Status) -> int:
        return sum(1 for v in self.lines if v.status is status)

    def count_unsafe(self) -> int:
        return sum(1 for v in self.lines if v.status is not Status.CLEAN)


def normalize_account(account: str) -> str:
    """An account number or IBAN without the spaces and hyphens a person adds for reading it, in capitals: two writings of one account compare equal."""
    return re.sub(r"[\s\-]", "", account).upper()


_IBAN_SHAPE = re.compile(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}")


def iban_checksum_fails(account: str) -> bool:
    """True for something that is shaped like an IBAN but does not pass its check digits (ISO 13616, mod 97): a typed or altered digit. Any other kind of account is not judged."""
    text = normalize_account(account)
    if not _IBAN_SHAPE.fullmatch(text):
        return False
    digits = "".join(str(int(c, 36)) for c in text[4:] + text[:4])
    return int(digits) % 97 != 1


_US_ACCOUNT = re.compile(r"(\d{9}):([0-9A-Z]{1,17})")  # `ROUTING:ACCOUNT`, how a US account is written wherever this module takes one (the colon says which part is which; a hyphen is dropped by `normalize_account`)


def aba_routing_ok(routing: str) -> bool:
    """A US routing number's check digit (the ABA weights 3, 7, 1): nine digits whose weighted sum is a multiple of ten."""
    if not re.fullmatch(r"\d{9}", routing):
        return False
    d = [int(c) for c in routing]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def us_account(account: str) -> tuple[str, str] | None:
    """`(routing number, account number)` for a `ROUTING:ACCOUNT` whose routing number's check digit holds, else None."""
    match = _US_ACCOUNT.fullmatch(normalize_account(account))
    return (match[1], match[2]) if match and aba_routing_ok(match[1]) else None


def aba_checksum_fails(account: str) -> bool:
    """True for something shaped like `ROUTING:ACCOUNT` whose routing number fails its check digit: a typed or altered digit (the same judgement `iban_checksum_fails` makes). Any other kind of account is not judged."""
    match = _US_ACCOUNT.fullmatch(normalize_account(account))
    return match is not None and not aba_routing_ok(match[1])


def batch_digest(lines: Sequence[BatchLine]) -> str:
    """Twelve hex characters of what the batch asks the bank to do (payee, account, amount, currency, reference, in order). The verdict names it, so it covers that batch and no other."""
    canonical = "\n".join(
        "|".join((ln.payee.strip().casefold(), normalize_account(ln.account), str(ln.amount), ln.currency, ln.reference.strip(), ln.invoice.strip())) for ln in lines
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def _current_account(known: Sequence[KnownAccount]) -> KnownAccount:
    """The account this vendor is paid on now: the one most recently paid or confirmed."""
    return max(known, key=lambda k: max(d for d in (k.last_paid, k.verified_on, date.min) if d is not None))


def _account_findings(line: BatchLine, vendor: str, accounts: Mapping[str, Sequence[KnownAccount]]) -> list[tuple[Finding, str]]:
    known = list(accounts.get(vendor, ()))
    given = normalize_account(line.account)
    if not known:
        return [(Finding.ACCOUNT_NOT_ON_FILE, f"no account of {vendor} is on file, so this is the first payment the books can check: a person confirms {given} with the vendor first")]
    current = _current_account(known)
    if given == current.account:
        return []
    same = next((k for k in known if k.account == given), None)
    when = current.last_paid or current.verified_on
    if same is not None:
        return [(Finding.ACCOUNT_USED_BEFORE, f"{given} was paid before, but the account {vendor} was last paid on is {current.account}" + (f" ({when})" if when else ""))]
    return [
        (
            Finding.ACCOUNT_CHANGED,
            f"{given} is not an account of {vendor} on file; the last one paid was {current.account}" + (f" ({when})" if when else "")
            + ": confirm the change by phone on the number already on file, then record the account as verified",
        )
    ]  # fmt: skip


def screen_batch(
    lines: Sequence[BatchLine],
    unread: Sequence[tuple[str, str]],
    vendors: VendorDirectory,
    invoices: Sequence[Invoice],
    owed: Mapping[str, tuple[str, Decimal]],
    holds: Mapping[str, Hold],
    accounts: Mapping[str, Sequence[KnownAccount]],
) -> BatchVerdict:
    """One verdict per line, in file order. `owed` is `invoice id -> (settled | partial | open, still owed)` as the reconciliation left it and `holds` the open holds by invoice id.
    A line the rules cannot judge is `review`, never `clean`: nothing here guesses that a payment is fine."""
    by_key = invoices_by_key(invoices)
    by_id = {i.id: i for i in invoices}
    seen_invoice: dict[str, int] = {}
    seen_payment: dict[tuple[str, str, Decimal, str], int] = {}
    verdicts: list[LineVerdict] = []
    for line in lines:
        findings: list[tuple[Finding, str]] = []
        resolved = vendors.resolve(line.payee)
        vendor = resolved[0] if resolved else None
        if iban_checksum_fails(line.account):
            findings.append((Finding.BAD_ACCOUNT, f"{normalize_account(line.account)} is shaped like an IBAN but its check digits are wrong: a digit was mistyped or changed"))
        if aba_checksum_fails(line.account):
            findings.append((Finding.BAD_ACCOUNT, f"{normalize_account(line.account)} is shaped like a US routing number and account, but the routing number's check digit is wrong: a digit was mistyped or changed"))
        if resolved is None:
            findings.append((Finding.UNKNOWN_PAYEE, f"{line.payee!r} is not a vendor in the books"))
        elif resolved[1] != "alias":
            findings.append((Finding.PAYEE_NAME_CLOSE, f"{line.payee!r} is only close to the vendor {vendor}'s name in the table"))
        refs = memo_invoice_refs(line.invoice) or memo_invoice_refs(line.reference)
        if not refs and (bare := invoice_ref(line.invoice)):
            refs = [bare]
        found: list[Invoice] = []
        if line.invoice_id:  # the run's own line: the invoice is the one with this id, whatever its number is shared with
            given = by_id.get(line.invoice_id)
            if given is None:
                findings.append((Finding.UNKNOWN_INVOICE, f"invoice {line.invoice_id} is not in the books"))
            elif vendor is not None and given.vendor != vendor:
                findings.append((Finding.NOT_THIS_VENDORS, f"invoice {given.number} belongs to {given.vendor}, not to {vendor}"))
            else:
                found = [given]
        elif not refs:
            findings.append((Finding.NO_INVOICE, "the line names no invoice, so nothing says what it pays: a person says what it is for"))
        elif vendor is not None:
            for ref in refs:
                inv, why = locate_invoice(ref, line.currency, vendor, by_key)
                if inv is not None:
                    found.append(inv)
                elif "belongs to" in why:
                    findings.append((Finding.NOT_THIS_VENDORS, f"invoice {ref_text(ref)}: {why}"))
                else:
                    findings.append((Finding.UNKNOWN_INVOICE, f"invoice {ref_text(ref)}: {why}"))
        found = list({i.id: i for i in found}.values())
        open_total = Decimal(0)
        for inv in found:
            state, left = owed.get(inv.id, ("open", inv.amount))
            if state != "settled":
                open_total += left
            if inv.id in holds:
                hold = holds[inv.id]
                findings.append((Finding.HELD, f"{inv.number} is on hold ({hold.reason}" + (f", {hold.evidence}" if hold.evidence else "") + ")"))
            if state == "settled":
                findings.append((Finding.ALREADY_PAID, f"{inv.number} is already settled in the ledger"))
            if inv.id in seen_invoice:
                findings.append((Finding.TWICE_IN_BATCH, f"{inv.number} is also paid by line {seen_invoice[inv.id]} of this batch"))
            seen_invoice.setdefault(inv.id, line.n)
        if found and open_total and line.amount > open_total and not any(f is Finding.ALREADY_PAID for f, _ in findings):
            findings.append((Finding.OVER_OWED, f"pays {line.amount} {line.currency} against {open_total} still owed on {', '.join(i.number for i in found)}"))
        if not found:  # a payment with no invoice to tell it apart is a repeat when the payee, account, amount and reference are all the same
            key = (vendor or line.payee.casefold(), normalize_account(line.account), line.amount, line.reference.strip().casefold())
            if key in seen_payment:
                findings.append((Finding.TWICE_IN_BATCH, f"the same payment as line {seen_payment[key]} of this batch"))
            seen_payment.setdefault(key, line.n)
        if vendor is not None:
            findings.extend(_account_findings(line, vendor, accounts))
        status = Status.CLEAN
        if findings:
            status = Status.BLOCKED if any(SEVERITY[f] is Status.BLOCKED for f, _ in findings) else Status.REVIEW
        verdicts.append(LineVerdict(line.n, status, tuple(findings), vendor, tuple(i.id for i in found)))
    return BatchVerdict(tuple(verdicts), tuple(unread), batch_digest(lines))

