"""An invoice file, and optionally a vendor file, as the finance module takes them: read, the vendors named, a name clash refused, before anything is stored (docs/TOOL_PATTERNS.md 192).

No store here, so a file can be checked (`make finance-invoices` with `--check`) on a machine with no database. What the rows may be, and what is left out, is `app/domains/finance/rules/ledger_files.py`'s.
"""
from collections.abc import Mapping
from dataclasses import dataclass

from app.domains.finance.rules.ledger_files import (
    InvoiceFile,
    InvoiceOptions,
    merged_vendors,
    read_invoice_file,
    read_vendor_file,
)
from app.domains.finance.rules.reconciliation import VendorDirectory


@dataclass(frozen=True)
class LedgerFileCheck:
    file: InvoiceFile
    vendors: Mapping[str, list[str]]  # vendor -> every name it may appear under (its own, then the ones a person listed)
    refusal: str | None  # why nothing should be stored; None when the file may go in

    @property
    def ok(self) -> bool:
        return self.refusal is None


def check_invoice_file(
    name: str,
    raw: bytes,
    vendors_name: str | None = None,
    vendors_raw: bytes | None = None,
    options: InvoiceOptions | None = None,
    *,
    strict: bool = False,
) -> LedgerFileCheck:
    """Raises `LedgerFileError` for a file nobody can read as invoices. A row that cannot be read does not refuse the file (it is stored as excluded, and the reconciliation says so) unless
    `strict` says a file with one is not to go in at all."""
    file = read_invoice_file(name, raw, options)
    listed = read_vendor_file(vendors_name or "the vendor file", vendors_raw) if vendors_raw is not None else None
    vendors = merged_vendors(file.invoices, listed)
    refusal = None
    try:
        VendorDirectory(vendors)
    except ValueError as exc:  # two vendors one name once case and punctuation are ignored: the same vendor entered twice
        refusal = f"{exc}: that is one vendor entered twice in the ERP; merge them there, or list one name under the other in the vendor file"
    if refusal is None and strict and file.unread:
        refusal = f"{len(file.unread)} row(s) could not be read, and --strict stores nothing from a file with one"
    return LedgerFileCheck(file, vendors, refusal)
