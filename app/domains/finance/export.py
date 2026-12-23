"""What leaves the finance module as a file: the open holds the payment run reads (docs/FINANCE_CONTROL.md).

Standard library and `app/domains/finance/rules/reconciliation.py` only. A file is a read of what a person already approved: building it changes nothing. Every text cell passes `safe_cell`: a vendor name is typed into an ERP by someone else, and a cell that begins with `=`, `+`, `-` or `@`
is a formula to a spreadsheet that opens the file (CSV injection), so it is written as text.
"""
import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.domains.finance.rules.reconciliation import CURRENCY_EXPONENT

HOLDS_HEADER = ("invoice_id", "invoice_number", "vendor", "amount", "currency", "reason", "evidence", "proposed_by", "action_id", "held_since")
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(text: str) -> str:
    """Text a spreadsheet will not run: a leading apostrophe, the way Excel and Sheets themselves write a literal."""
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def amount_text(amount: Decimal, currency: str) -> str:
    """The amount in the currency's own decimals and no thousands separator, so an importer reads it without guessing."""
    return f"{amount:.{CURRENCY_EXPONENT.get(currency, 2)}f}"


@dataclass(frozen=True)
class HoldRow:
    action_id: int
    invoice_id: str
    invoice_number: str  # "" when the invoice is no longer in the ledger
    vendor: str
    amount: Decimal  # still owed when the hold was recorded
    currency: str
    reason: str
    evidence: str | None
    proposed_by: str
    held_since: datetime | None


def _csv(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _stamp(at: datetime | None) -> str:
    return at.isoformat(timespec="seconds") if at is not None else ""


def holds_csv(rows: Sequence[HoldRow]) -> str:
    return _csv(
        HOLDS_HEADER,
        [
            [
                safe_cell(r.invoice_id),
                safe_cell(r.invoice_number),
                safe_cell(r.vendor),
                amount_text(r.amount, r.currency),
                r.currency,
                r.reason,
                safe_cell(r.evidence or ""),
                safe_cell(r.proposed_by),
                str(r.action_id),
                _stamp(r.held_since),
            ]
            for r in rows
        ],
    )
