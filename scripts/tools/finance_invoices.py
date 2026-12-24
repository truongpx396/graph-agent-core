"""Reads the ERP's invoices (and, if given, its vendor list) into a tenant's ledger, so the assistant has real bills to match payments to (docs/TOOL_PATTERNS.md 192):
`make finance-invoices ARGS="--tenant ecorp --invoices bills.csv --vendors vendors.csv --currency USD --format us"`; with `--check` the files are only read and described, no database.

An operator tool, not an ERP integration: a person exports from the ERP and runs it, as `make finance-statement` does for the bank's side. It adds what is new, updates a bill that arrives
again changed and deletes nothing, so a second export that overlaps the first adds nothing twice.

What it will not do: it never repairs a row (one it cannot read is said, with its row number, and stored as excluded); it never takes a sign for a kind (a credit note is one only when its type
says so); it does not add up the lines of a bill (a file with several rows for one bill is refused for those rows: export one row per bill); and it never changes where a vendor is paid.
Each column may carry the names the common ERPs use (`Bill no.`, `Supplier`, `InvoiceNumber`, `Due Date`...). An export with no id column of the ERP's own needs `--id-from-number`.

Prints counts, row numbers and reasons, and the invoices' total per currency (to compare with the ERP's own report); never a vendor or one bill's amount. Exit code: 0 read (and stored), 1 refused (a vendor entered twice, or `--strict` with a row unread), 2 a file that cannot be read.
"""
import argparse
import asyncio
import sys
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from app.bootstrap import wire
from app.domains.finance.rules.ledger_files import (
    InvoiceOptions,
    LedgerFileError,
    total_by_currency,
)
from app.domains.finance.rules.reconciliation import InvoiceKind, SourceFormat
from app.domains.finance.rules.statement_files import CSV_PRESETS
from app.domains.finance.usecases import (
    LedgerFileCheck,
    check_invoice_file,
    import_invoice_file,
)


def options_from(args: argparse.Namespace) -> InvoiceOptions:
    fmt = CSV_PRESETS[args.format] if args.format else SourceFormat(date=args.date_format, decimal=args.decimal, thousands=args.thousands)
    return InvoiceOptions(fmt=fmt, currency=args.currency.upper() if args.currency else None, id_from_number=args.id_from_number)


def describe(check: LedgerFileCheck) -> list[str]:
    f = check.file
    bills = sum(1 for i in f.invoices if i.kind is InvoiceKind.INVOICE)
    out = [f"{f.name}: {bills} invoice(s), {len(f.invoices) - bills} credit note(s), {len(check.vendors)} vendor(s), {len(f.unread)} row(s) not read, {len(f.left_out)} left out"]
    totals: dict[str, Decimal] = total_by_currency(f.invoices)
    if totals:
        out.append("  invoices add up to " + ", ".join(f"{amount} {currency}" for currency, amount in sorted(totals.items())) + " (credit notes not taken off): compare with the ERP's own report")
    out += [f"  could not read row {n}: {why}" for n, why in f.unread[:20]]
    if len(f.unread) > 20:
        out.append(f"  ... and {len(f.unread) - 20} more")
    out += [f"  left out row {n}: {why}" for n, why in f.left_out[:10]]
    out += [f"  note: {note}" for note in f.notes]
    return out


async def run(args: argparse.Namespace) -> int:
    options = options_from(args)
    raw = args.invoices.read_bytes()
    vendors_raw = args.vendors.read_bytes() if args.vendors else None
    vendors_name = args.vendors.name if args.vendors else None
    try:
        if args.check:
            check, result = check_invoice_file(args.invoices.name, raw, vendors_name, vendors_raw, options, strict=args.strict), None
            if not check.ok:
                raise ValueError(check.refusal)
        else:
            check, result = await import_invoice_file(args.tenant, args.invoices.name, raw, vendors_name, vendors_raw, options, strict=args.strict)
    except LedgerFileError as exc:
        print(f"{args.invoices.name} cannot be read as a list of invoices: {exc}")
        return 2
    except ValueError as exc:  # LedgerFileRefusedError, or the store's refusal of a name that already belongs to another vendor
        print(f"{args.invoices.name}: refused, nothing stored: {exc}")
        return 1
    print("\n".join(describe(check)))
    if result is not None:
        print(
            f"  stored: {result.invoices_added} invoice(s) added, {result.invoices_unchanged} already there, {len(result.invoices_changed)} changed"
            + (f" (open actions to recheck: {', '.join(str(a) for a in result.actions_to_recheck)})" if result.actions_to_recheck else "")
        )
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--invoices", type=Path, required=True, help="the ERP's invoices and credit notes (CSV), one row per bill")
    p.add_argument("--vendors", type=Path, help="the ERP's vendor list (CSV): a column named like a name a bank may print (company, legal name, alias) is one")
    p.add_argument("--tenant", help="the tenant whose ledger the invoices go to (not needed with --check)")
    p.add_argument("--check", action="store_true", help="only read and describe the files: no database, nothing stored")
    p.add_argument("--strict", action="store_true", help="store nothing from a file with a row that cannot be read (by default those rows are stored as excluded and said)")
    p.add_argument("--id-from-number", action="store_true", help="the file has no id of the ERP's own: a bill is its vendor and its number")
    p.add_argument("--currency", help="the currency of the amounts, when the file has no currency column")
    group = p.add_argument_group("how the ERP writes dates and numbers (default: ISO)")
    group.add_argument("--format", choices=sorted(CSV_PRESETS), help="a preset (us, uk, eu, de, iso, and the two-digit-year forms)")
    group.add_argument("--date-format", default="%Y-%m-%d", help="a strptime format, with --decimal and --thousands, when no --format fits")
    group.add_argument("--decimal", default=".")
    group.add_argument("--thousands", default=",")
    return p


def main(argv: Sequence[str] | None = None) -> None:
    args = parser().parse_args(argv)
    if not args.check:
        if not args.tenant:
            raise SystemExit("--tenant is required unless --check is given")
        wire()
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
