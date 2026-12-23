"""Invoice and vendor files as the ledger takes them: an ERP's list of bills and credit notes, and its vendors (docs/TOOL_PATTERNS.md 192).

Standard library and `app/domains/finance/rules/reconciliation.py` only, so the same reading runs in a tool, a job and a test. The ledger's invoices are the ERP's to own, so what comes in here is
the ERP's own rows and nothing is repaired: a row that cannot be read is reported with its reason and left out (never guessed), and a rule below is stricter than a spreadsheet would be
wherever a guess would put a wrong number in the books:

- the sign of an amount never says what a row IS: a credit note is one only when the kind column says so, and a negative amount on a bill is refused;
- an id that appears on several rows with different amounts is a line-item export (one row per line of a bill), and the lines are not added up here: those rows are refused, because a
  bill's total is the ERP's number and a person exports totals;
- a row whose status says it is void, deleted or a draft, or whose type says it is a payment, is left out and said, not read.

No ERP names its columns the same way, and none was available to check against: the names below are what the layouts these systems document use (QuickBooks's bill import, Xero's
bill template, the year test's own file), matched ignoring case, spaces and punctuation. The ERP's own id for each row is required, because it is what makes a second export update a
bill instead of adding it.
"""
import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.domains.finance.rules.callback import (
    EMAIL,
    PHONE,
    normalize_email,
    normalize_phone,
)
from app.domains.finance.rules.reconciliation import (
    Invoice,
    InvoiceKind,
    RowError,
    SourceFormat,
    parse_amount,
    parse_date,
)
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    TIME_OF_DAY,
    StatementFileError,
    decode_text,
)


class LedgerFileError(ValueError):
    """A file nobody can read as a list of invoices or vendors; the message says why."""


@dataclass(frozen=True)
class InvoiceOptions:
    fmt: SourceFormat = CSV_PRESETS["iso"]
    currency: str | None = None  # for an ERP export with no currency column (the company's own currency)
    id_from_number: bool = False  # for an export with no id column (Oracle's payables report has none): a bill is its vendor and its number, which an ERP keeps unique


@dataclass(frozen=True)
class InvoiceFile:
    name: str
    invoices: tuple[Invoice, ...]
    unread: tuple[tuple[int, str], ...]  # (row, why): the row is NOT in `invoices`
    left_out: tuple[tuple[int, str], ...]  # (row, why): a void bill, a payment, a total line: nothing to read, said anyway
    notes: tuple[str, ...]


# What a column may be called, in the order tried. Compared as lower-case letters and digits only, so `Bill No.`, `*InvoiceNumber` and `due_date` all resolve.
_INVOICE_COLUMNS: Mapping[str, tuple[str, ...]] = {
    "id": ("id", "internalid", "transactionid", "txnid", "billid", "invoiceid", "docid", "documentid", "recordid"),
    "vendor": ("vendor", "vendorname", "supplier", "suppliername", "contactname", "contact", "payee", "name"),
    "number": ("number", "num", "billno", "billnumber", "billnum", "invoice", "invoiceno", "invoicenumber", "docnumber", "documentnumber"),
    "amount": ("amount", "total", "totalamount", "billamount", "invoiceamount", "grosstotal"),
    "currency": ("currency", "invoicecurrency", "currencycode", "ccy", "curr"),
    "kind": ("kind", "type", "invoicetype", "transactiontype", "documenttype", "doctype"),
    "issued": ("issued", "issuedate", "billdate", "invoicedate", "txndate", "transactiondate", "date"),
    "due": ("due", "duedate", "datedue"),
    "status": ("status", "state", "docstatus", "documentstatus"),
}
_REQUIRED = ("vendor", "number", "amount")
_VENDOR_COLUMNS = {"vendor": ("vendor", "vendorname", "supplier", "suppliername", "contactname", "contact")}  # `name` is an alias here, not the vendor
_ALIAS_COLUMNS = ("name", "alias", "aka", "bankname", "payername", "company", "companyname", "legalname")
_PHONE_COLUMNS = ("phone", "telephone", "tel", "phonenumber", "mainphone", "contactphone", "mobile")
_EMAIL_COLUMNS = ("email", "emailaddress", "mainemail", "contactemail")

_KINDS = {
    **dict.fromkeys(("", "invoice", "bill", "standard", "supplier_invoice", "vendor_invoice"), InvoiceKind.INVOICE),  # `standard` is Oracle Payables' (always positive)
    **dict.fromkeys(("credit_note", "credit", "vendor_credit", "supplier_credit", "credit_memo", "bill_credit", "supplier_credit_note", "vendor_credit_note", "debit_memo"), InvoiceKind.CREDIT_NOTE),  # Oracle: a credit memo is always negative, a debit memo a credit the buyer enters
}
_NOT_BILLS = {"payment", "bill_payment", "expense", "check", "cheque", "journal_entry", "deposit", "transfer"}
_NOT_LIVE = {"void", "voided", "deleted", "draft", "cancelled", "canceled", "rejected", "inactive"}


def _key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", header.casefold())


def _resolve(header: Sequence[str], columns: Mapping[str, tuple[str, ...]]) -> dict[str, int]:
    keys = [_key(h) for h in header]
    found: dict[str, int] = {}
    for field, names in columns.items():
        for name in names:
            if name in keys:
                found[field] = keys.index(name)
                break
    return found


def _records(raw: bytes, columns: Mapping[str, tuple[str, ...]], required: Sequence[str], what: str) -> tuple[list[tuple[int, list[str]]], dict[str, int], list[str], list[str]]:
    """`(rows with their line numbers, column positions, header, notes)`. A report puts a title above the header, so the header is the first row (of the first 15) that names every required column."""
    try:
        text, note = decode_text(raw)
    except StatementFileError as exc:
        raise LedgerFileError(str(exc)) from None
    head = text[:2000]
    reader = csv.reader(io.StringIO(text), delimiter=";" if head.count(";") > head.count(",") else ",")
    rows = [(reader.line_num, r) for r in reader if any(c.strip() for c in r)]
    for at, (_, row) in enumerate(rows[:15]):
        positions = _resolve(row, columns)
        if all(r in positions for r in required):
            return rows[at + 1 :], positions, row, [note] if note else []
    first = ", ".join(c.strip() for c in rows[0][1] if c.strip()) if rows else "none"
    raise LedgerFileError(f"{what} has no header with a column for {', '.join(required)} (the first row has: {first}); an open balance is not an amount, it changes when the bill is paid")


def _signed(raw: str) -> tuple[bool, str]:
    """`(negative, digits)`: `-50.00`, `(50.00)` and `50.00-` are all minus 50."""
    text = raw.strip()
    negative = text.startswith("-") or text.endswith("-") or (text.startswith("(") and text.endswith(")"))
    return negative, text.strip("-() ")


def read_invoice_file(name: str, raw: bytes, options: InvoiceOptions | None = None) -> InvoiceFile:
    """Every readable row as an `Invoice`; the rest said, not repaired. Raises `LedgerFileError` for a file with no usable header."""
    opts = options or InvoiceOptions()
    rows, at, _, notes = _records(raw, _INVOICE_COLUMNS, _REQUIRED, name)
    if "id" not in at and not opts.id_from_number:
        raise LedgerFileError(f"{name} has no id column: give the ERP's own id for each bill (a second export updates a bill by it), or say the vendor and the number are the id (--id-from-number)")
    if "currency" not in at and not opts.currency:
        raise LedgerFileError(f"{name} has no currency column and no --currency was given: the file does not say what its amounts are in")
    read: dict[str, tuple[int, Invoice]] = {}
    unread: list[tuple[int, str]] = []
    left_out: list[tuple[int, str]] = []
    refused_ids: dict[str, str] = {}
    repeats = 0

    def cell(row: list[str], field: str) -> str:
        i = at.get(field)
        return row[i].strip() if i is not None and i < len(row) else ""

    for n, row in rows:
        if re.match(r"(?i)^total\b", next((c.strip() for c in row if c.strip()), "")):
            left_out.append((n, "a total line"))
            continue
        kind_text = re.sub(r"[^a-z]+", "_", cell(row, "kind").casefold()).strip("_")
        if kind_text in _NOT_BILLS:
            left_out.append((n, f"type {cell(row, 'kind')!r} is not a bill or a credit"))
            continue
        if cell(row, "status").casefold() in _NOT_LIVE:
            left_out.append((n, f"status {cell(row, 'status')!r}: not a live bill"))
            continue
        try:
            if kind_text not in _KINDS:
                raise RowError(f"type {cell(row, 'kind')!r} is not a bill, a credit note or a payment")
            kind = _KINDS[kind_text]
            vendor, number = cell(row, "vendor"), cell(row, "number")
            if not vendor:
                raise RowError("no vendor")
            if opts.id_from_number:
                if not number:
                    raise RowError("no number to make an id from")
                ident = f"{vendor}/{number}"
            elif not (ident := cell(row, "id")):
                raise RowError("no id")
            currency = (cell(row, "currency") or opts.currency or "").upper()
            negative, digits = _signed(cell(row, "amount"))
            if negative and kind is InvoiceKind.INVOICE:
                raise RowError(f"amount {cell(row, 'amount')!r} is negative on a bill: a credit is one only when its type says credit note (a sign never decides)")
            amount = parse_amount(digits, currency, opts.fmt, allow_zero=True)
            if amount == 0:
                raise RowError("an amount of zero is not an invoice")
            issued, due = (_day(cell(row, f), opts.fmt) for f in ("issued", "due"))
        except RowError as exc:
            unread.append((n, str(exc)))
            continue
        invoice = Invoice(ident, vendor, number, amount, currency, kind, issued, due)
        if ident in refused_ids:
            unread.append((n, refused_ids[ident]))
        elif ident in read and read[ident][1] != invoice:
            why = f"id {ident!r} is on more than one row with different content: a line-item export (one row per line of a bill) is not added up here; export one row per bill"
            refused_ids[ident] = why
            unread += [(read.pop(ident)[0], why), (n, why)]
        elif ident not in read:
            read[ident] = (n, invoice)
        else:
            repeats += 1
    if repeats:
        notes.append(f"{repeats} row(s) repeat an earlier row exactly (a bill with several lines whose bill-level amount is repeated on each): read once")
    if "currency" not in at:
        notes.append(f"no currency column: every amount is read as {(opts.currency or '').upper()}")
    blank = sum(1 for _, inv in read.values() if not inv.number)
    if blank:
        notes.append(f"{blank} bill(s) have no number: a bank's memo cannot name them, only their amount can place them")
    return InvoiceFile(name, tuple(inv for _, inv in sorted(read.values(), key=lambda pair: pair[0])), tuple(sorted(unread)), tuple(left_out), tuple(notes))


def _day(text: str, fmt: SourceFormat) -> date | None:
    return parse_date(TIME_OF_DAY.sub("", text), fmt) if text else None


def read_vendor_file(name: str, raw: bytes) -> dict[str, list[str]]:
    """`vendor -> the other names it appears under`: any column named like a name a bank might print (company, legal name, alias) is one. A vendor list with none lists vendors only."""
    rows, at, header, _ = _records(raw, _VENDOR_COLUMNS, ("vendor",), name)
    alias_at = [i for i, h in enumerate(header) if _key(h) in _ALIAS_COLUMNS and i != at["vendor"]]
    vendors: dict[str, list[str]] = {}
    for _, row in rows:
        vendor = row[at["vendor"]].strip() if at["vendor"] < len(row) else ""
        if not vendor:
            continue
        names = vendors.setdefault(vendor, [])
        names += [row[i].strip() for i in alias_at if i < len(row) and row[i].strip() and row[i].strip() not in names]
    return vendors


def read_vendor_contacts(name: str, raw: bytes) -> dict[str, list[tuple[str, str]]]:
    """`vendor -> [(kind, value)]` for the phone and email columns of a vendor file (`phone` or `email`, normalized: `callback.normalize_phone`). A value that is not a number or an address is left out,
    and a vendor with none is absent. These are where a callback goes (docs/TOOL_PATTERNS.md 196): read from the ERP's own list, never from an email."""
    rows, at, header, _ = _records(raw, _VENDOR_COLUMNS, ("vendor",), name)
    phone_at = [i for i, h in enumerate(header) if _key(h) in _PHONE_COLUMNS]
    email_at = [i for i, h in enumerate(header) if _key(h) in _EMAIL_COLUMNS]
    contacts: dict[str, list[tuple[str, str]]] = {}
    for _, row in rows:
        vendor = row[at["vendor"]].strip() if at["vendor"] < len(row) else ""
        if not vendor:
            continue
        found = [(PHONE, normalize_phone(row[i])) for i in phone_at if i < len(row)] + [(EMAIL, normalize_email(row[i])) for i in email_at if i < len(row)]
        listed = contacts.get(vendor, [])
        added = [(kind, value) for kind, value in found if value and (kind, value) not in listed]
        if added:
            contacts[vendor] = listed + added
    return contacts


def merged_vendors(invoices: Sequence[Invoice], listed: Mapping[str, Sequence[str]] | None = None) -> dict[str, list[str]]:
    """Each vendor under its own name (what the ERP prints is a name a bank may print too) plus the names a person listed. Two vendors whose names are one once case and punctuation
    are ignored (`Acme Inc` and `ACME, Inc.`) are the same vendor entered twice in the ERP: `VendorDirectory` refuses that, and the message names both."""
    merged: dict[str, list[str]] = {}
    for vendor in dict.fromkeys([i.vendor for i in invoices] + list(listed or {})):
        merged[vendor] = [vendor] + [n for n in (listed or {}).get(vendor, ()) if n != vendor]
    return merged


def total_by_currency(invoices: Sequence[Invoice]) -> dict[str, Decimal]:
    """What the file adds up to per currency, for a person to compare with the ERP's own report: bills only, credit notes not taken off."""
    totals: dict[str, Decimal] = {}
    for inv in invoices:
        if inv.kind is InvoiceKind.INVOICE:
            totals[inv.currency] = totals.get(inv.currency, Decimal(0)) + inv.amount
    return totals

