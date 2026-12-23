"""Reading a payment file into the lines `payment_screen.screen_batch` checks: a CSV a person or an AP tool exports, or an ISO 20022 `pain.001` credit-transfer file.

The standard library, and `xml_read` for the XML (`defusedxml`, which refuses a document type declaration). A row that cannot be read is *reported* with its position, never repaired or skipped silently (`unread`): a batch with one is not safe, because a payment
nobody could read is a payment nobody screened. A payment file's amounts are machine-written (a dot for the decimal), so `PAYMENT_FILE_FORMAT` is fixed and not a per-bank guess.
"""
import csv
import io
import re
from collections.abc import Sequence

from app.core.xml_read import (
    XmlInvalidError,
    XmlRefusedError,
    descendants,
    first,
    local,
)
from app.core.xml_read import parse as parse_xml
from app.core.xml_read import text as xml_text
from app.domains.finance.rules.payment_screen import BatchLine
from app.domains.finance.rules.reconciliation import (
    RowError,
    SourceFormat,
    parse_amount,
)

PAYMENT_FILE_FORMAT = SourceFormat(date="%Y-%m-%d", decimal=".", thousands=",")
MAX_LINES = 5000  # a batch for a person to look at; a larger file is a different job
MAX_BYTES = 5_000_000

_COLUMNS: dict[str, tuple[str, ...]] = {
    "payee": ("payee", "beneficiary", "beneficiary_name", "vendor", "name", "creditor"),
    "account": ("account", "iban", "beneficiary_account", "account_number", "creditor_account"),
    "amount": ("amount", "instructed_amount", "value"),
    "currency": ("currency", "ccy", "cur"),
    "reference": ("reference", "memo", "remittance", "remittance_info", "description", "details"),
    "invoice": ("invoice", "invoice_number", "invoice_no", "invoice_ref"),
}
_REQUIRED = ("payee", "account", "amount", "currency")


class BatchFileError(ValueError):
    """The file as a whole cannot be read as a payment batch; the message is for the person."""


def _header_map(header: Sequence[str]) -> dict[str, int]:
    cleaned = [re.sub(r"[^a-z0-9]+", "_", h.strip().casefold()).strip("_") for h in header]
    found: dict[str, int] = {}
    for field, names in _COLUMNS.items():
        for name in names:
            if name in cleaned:
                found[field] = cleaned.index(name)
                break
    missing = [f for f in _REQUIRED if f not in found]
    if missing:
        raise BatchFileError(f"the file has no column for {', '.join(missing)} (columns found: {', '.join(h.strip() for h in header)})")
    return found


def _line(n: int, payee: str, account: str, amount: str, currency: str, reference: str, invoice: str) -> BatchLine:
    currency = currency.strip().upper()
    for label, value in (("payee", payee), ("account", account), ("currency", currency)):
        if not value.strip():
            raise RowError(f"{label} is missing")
    return BatchLine(n, payee.strip(), account.strip(), parse_amount(amount, currency, PAYMENT_FILE_FORMAT), currency, reference.strip(), invoice.strip())


def _guard(size: int, count: int) -> None:
    if size > MAX_BYTES:
        raise BatchFileError(f"the file is {size:,} bytes; a batch to screen is at most {MAX_BYTES:,}")
    if count > MAX_LINES:
        raise BatchFileError(f"the file has {count:,} payments; a batch to screen is at most {MAX_LINES:,}")


def parse_csv(text: str) -> tuple[list[BatchLine], list[tuple[str, str]]]:
    """`(lines, unread)`. The first row is the header; `payee`, `account`, `amount` and `currency` are required, `reference` and `invoice` are used when present."""
    _guard(len(text.encode()), text.count("\n"))
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    rows = [r for r in rows if any(cell.strip() for cell in r)]
    if not rows:
        raise BatchFileError("the file is empty")
    cols = _header_map(rows[0])
    lines: list[BatchLine] = []
    unread: list[tuple[str, str]] = []
    for n, row in enumerate(rows[1:], start=1):
        cell = {f: (row[i] if i < len(row) else "") for f, i in cols.items()}
        try:
            lines.append(_line(n, cell["payee"], cell["account"], cell["amount"], cell["currency"], cell.get("reference", ""), cell.get("invoice", "")))
        except RowError as exc:
            unread.append((f"row {n}", str(exc)))
    return lines, unread


def parse_pain001(raw: bytes) -> tuple[list[BatchLine], list[tuple[str, str]]]:
    """The credit transfers of a `pain.001` file: creditor name, account (IBAN, or another id), instructed amount and currency, remittance text and the referred invoice number."""
    _guard(len(raw), raw.count(b"<CdtTrfTxInf"))
    try:
        root = parse_xml(raw)
    except (XmlRefusedError, XmlInvalidError) as exc:
        raise BatchFileError(str(exc)) from None
    lines: list[BatchLine] = []
    unread: list[tuple[str, str]] = []
    n = 0
    for tx in descendants(root, "CdtTrfTxInf"):
        n += 1
        amount = first(tx, "Amt", "InstdAmt")
        account = first(tx, "CdtrAcct", "Id")
        account_id = xml_text(first(account, "IBAN")) or xml_text(first(account, "Othr", "Id")) if account is not None else ""
        remittance = first(tx, "RmtInf")
        free_text = " ".join(xml_text(e) for e in (remittance if remittance is not None else []) if local(e.tag) == "Ustrd")
        invoice = xml_text(first(remittance, "Strd", "RfrdDocInf", "Nb")) if remittance is not None else ""
        try:
            lines.append(_line(n, xml_text(first(tx, "Cdtr", "Nm")), account_id, xml_text(amount), amount.get("Ccy", "") if amount is not None else "", free_text, invoice))
        except RowError as exc:
            unread.append((f"payment {n}", str(exc)))
    _guard(len(raw), n)
    if n == 0:
        raise BatchFileError("no credit transfer (CdtTrfTxInf) in the file: it is not a pain.001 payment file")
    return lines, unread


def parse_batch(name: str, raw: bytes) -> tuple[list[BatchLine], list[tuple[str, str]]]:
    """By the content, not the name: a file that starts like XML is read as pain.001, anything else as CSV."""
    if raw.lstrip()[:1] == b"<":
        return parse_pain001(raw)
    try:
        return parse_csv(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise BatchFileError(f"{name} is not UTF-8 text") from None
