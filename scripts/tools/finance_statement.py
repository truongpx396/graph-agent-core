"""Reads a bank's statement files into a tenant's ledger: `make finance-statement ARGS="--tenant ecorp november.sta october.xml"` (docs/TOOL_PATTERNS.md 191).

MT940 (SWIFT), camt.053 (ISO 20022) and a bank's CSV go through the one import that already requires a statement to foot: the opening balance plus the lines must equal the closing
balance exactly, or the whole file is sent back with how far off it is and nothing is stored. `--check` does only that, reads nothing from a database and stores nothing, so a file can be
looked at on any machine before it is imported.

The format is found from the content. A CSV does not say what it is, so it needs `--currency` and `--format` (`us`, `us-short` (two-digit years), `eu`, `eu-dash`, `de`, `de-short`, `iso`, or `--date-format` with `--decimal` and
`--thousands`), and when it has one signed amount column, `--negative out|in`: the same sign means opposite things on different banks, so it is never guessed. A file's own name for an
account (an IBAN) is mapped to the ledger's with `--account IBAN=label`; a file with more than one account needs it.

Exit codes: 0 every statement foots (and was stored, without `--check`), 1 a statement did not foot or the store refused it, 2 a file cannot be read as a statement. Nothing a bank wrote
(a payee, a memo) is printed: counts, dates, balances and the position of a row that could not be read.
"""
import argparse
import asyncio
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.bootstrap import wire
from app.domains.finance.rules.reconciliation import Direction, SourceFormat
from app.domains.finance.rules.statement_files import (
    CSV_PRESETS,
    CsvOptions,
    StatementFileError,
)
from app.domains.finance.usecases import (
    FileCheck,
    check_statement_file,
    import_statement_file,
)


def accounts_from(pairs: list[str]) -> dict[str, str]:
    named: dict[str, str] = {}
    for pair in pairs:
        file_name, sep, label = pair.partition("=")
        if not sep or not file_name.strip() or not label.strip():
            raise SystemExit(f"--account takes the file's name for the account and the ledger's label: {pair!r} is not IBAN=label")
        named[file_name.strip()] = label.strip()
    return named


def _money(raw: str | None, flag: str) -> Decimal | None:
    if raw is None:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        raise SystemExit(f"{flag} {raw!r} is not a number (write it with a dot: 1234.50)") from None


def csv_options_from(args: argparse.Namespace) -> CsvOptions | None:
    if args.format is None and args.date_format is None:
        return None
    if not args.currency:
        raise SystemExit("a CSV needs --currency: the file does not say which currency its amounts are in")
    fmt = CSV_PRESETS[args.format] if args.format else SourceFormat(date=args.date_format, decimal=args.decimal, thousands=args.thousands)
    return CsvOptions(
        fmt=fmt,
        account=args.csv_account,
        currency=args.currency.upper(),
        negative_is=Direction(args.negative) if args.negative else None,
        opening=_money(args.opening, "--opening"),
        closing=_money(args.closing, "--closing"),
    )


def describe(path: Path, check: FileCheck) -> list[str]:
    out = []
    for c in check.statements:
        p = c.parsed
        verdict = "foots" if c.refusal is None else f"DOES NOT FOOT: {c.refusal}"
        out.append(f"{path.name}: {c.label} ({len(c.lines)} lines, {c.statement.start} to {c.statement.end}, {c.statement.opening} to {c.statement.closing} {c.statement.currency}): {verdict}")
        out += [f"  could not read {where}: {why}" for where, why in p.unread]
        out += [f"  note: {note}" for note in p.notes]
    out += [f"  gap: {gap}" for gap in check.gaps]
    return out


async def run(args: argparse.Namespace) -> int:
    accounts, options = accounts_from(args.account), csv_options_from(args)
    code = 0
    for path in args.files:
        raw = path.read_bytes()
        try:
            if args.check:
                check = check_statement_file(path.name, raw, accounts, options)
                results: list[Any] = []  # `ImportResult`s: the module publishes the use case, not the port's type
            else:
                check, results = await import_statement_file(args.tenant, path.name, raw, accounts, options)
        except StatementFileError as exc:
            print(f"{path.name} cannot be read as a statement: {exc}")
            code = max(code, 2)
            continue
        except ValueError as exc:  # the store's refusals (a different statement already on file for the account and day): `StatementFileError` was caught above
            print(f"{path.name}: refused, nothing more stored from this file: {exc}")
            code = max(code, 1)
            continue
        print("\n".join(describe(path, check)))
        if not check.ok:
            code = max(code, 1)
        elif results:
            print(f"  stored: {sum(r.lines_added for r in results)} lines added, {sum(r.lines_unchanged for r in results)} already there" + (f", {sum(len(r.lines_conflicting) for r in results)} conflicting (kept as they were)" if any(r.lines_conflicting for r in results) else ""))
    return code


def add_file_arguments(p: argparse.ArgumentParser) -> None:
    """The options that say what a statement file is: shared with `finance_year`, which reads the same files."""
    p.add_argument("--account", action="append", default=[], metavar="IBAN=label", help="the ledger's label for an account the file names (repeat for several)")
    csv_group = p.add_argument_group("a CSV (it does not describe itself)")
    csv_group.add_argument("--format", choices=sorted(CSV_PRESETS), help="how the bank writes dates and numbers")
    csv_group.add_argument("--date-format", help="a strptime format, with --decimal and --thousands, when no --format fits")
    csv_group.add_argument("--decimal", default=".")
    csv_group.add_argument("--thousands", default=",")
    csv_group.add_argument("--currency", help="the currency of the amounts")
    csv_group.add_argument("--csv-account", default="main", help="the ledger's label for the account the CSV is of")
    csv_group.add_argument("--negative", choices=["out", "in"], help="with one signed amount column: which way a negative amount moved money")
    csv_group.add_argument("--opening", help="the opening balance, when the CSV has no running-balance column")
    csv_group.add_argument("--closing", help="the closing balance, when the CSV has no running-balance column")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", type=Path, help="statement files: MT940, camt.053 or a bank's CSV")
    p.add_argument("--tenant", help="the tenant whose ledger the statements go to (not needed with --check)")
    p.add_argument("--check", action="store_true", help="only read and foot the files: no database, nothing stored")
    add_file_arguments(p)
    return p


def main() -> None:
    args = parser().parse_args()
    if not args.check:
        if not args.tenant:
            raise SystemExit("--tenant is required unless --check is given")
        wire()
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
