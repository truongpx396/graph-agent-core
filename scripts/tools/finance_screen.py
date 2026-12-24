"""Screens a payment batch before it goes to the bank, and keeps the vendor accounts the screen compares it with (docs/TOOL_PATTERNS.md 190): `make finance-screen ARGS="check batch.csv --tenant ecorp"`.

`check FILE` reads a CSV or a pain.001 file, screens every payment against the tenant's books (held or already-paid invoices, a payee that is not a vendor, an account that is not the one
this vendor was last paid on, ...) and prints a verdict. It WRITES NOTHING. The exit code is the gate for a payment run: 0 only when the batch is safe (every payment clean, nothing unread), 1 when it is
not, 2 when the file cannot be read as a payment batch. `--flagged` prints only the payments that need a person.

The accounts are a person's to keep, never a tool's: `accounts import FILE` (vendor, account, last_paid) loads the payment history, `accounts verify` records that a person confirmed an account with
the vendor by phone on a number the books already held, `accounts paid FILE --on DAY` remembers a batch's accounts as paid but only for a batch that is safe right now, and `accounts list` shows them.
A batch for the team (a notice in Slack and a screening run in the finance domain) is `scripts/jobs/finance_batch_screen.py`. Needs Postgres (`make up`) and `make appdata-migrate`.
"""
import argparse
import asyncio
import csv
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from app.bootstrap import wire
from app.domains.finance import usecases
from app.domains.finance.rules.payment_files import BatchFileError
from app.domains.finance.usecases import report, screen_file


async def check(tenant: str, path: Path, *, flagged: bool) -> int:
    try:
        lines, verdict = await screen_file(tenant, path.name, path.read_bytes())
    except BatchFileError as exc:
        print(f"{path.name} cannot be read as a payment batch: {exc}")
        return 2
    print(report(lines, verdict, only_flagged=flagged))
    return 0 if verdict.safe else 1


def _history(path: Path) -> list[tuple[str, str, date | None]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [(r["vendor"].strip(), r["account"].strip(), date.fromisoformat(r["last_paid"]) if r.get("last_paid", "").strip() else None) for r in csv.DictReader(handle)]


async def accounts(args: argparse.Namespace) -> int:
    if args.action == "import":
        added, refused = await usecases.import_vendor_accounts(args.tenant, _history(args.file))
        print(f"{added} account(s) added" + ("; refused: " + "; ".join(refused) if refused else ""))
        return 1 if refused else 0
    if args.action == "verify":
        new = await usecases.verify_vendor_account(args.tenant, args.vendor, args.account, args.by, date.fromisoformat(args.on) if args.on else date.today())
        print(f"{args.vendor}: {args.account} recorded as confirmed by {args.by} ({'new' if new else 'already known'})")
        return 0
    if args.action == "paid":
        try:
            added = await usecases.record_paid(args.tenant, args.file.name, args.file.read_bytes(), date.fromisoformat(args.on))
        except (ValueError, BatchFileError) as exc:
            print(str(exc))
            return 1
        print(f"recorded as paid on {args.on}; {added} new account(s)")
        return 0
    for vendor, known in await usecases.list_accounts(args.tenant):
        print(f"{vendor} | {known.account} | last paid {known.last_paid or '-'} | confirmed {known.verified_on or '-'}")
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="screen a batch file; writes nothing")
    c.add_argument("file", type=Path)
    c.add_argument("--flagged", action="store_true", help="print only the payments that need a person")
    a = sub.add_parser("accounts", help="the accounts each vendor is paid on")
    a.add_argument("action", choices=["import", "verify", "paid", "list"])
    a.add_argument("file", type=Path, nargs="?")
    a.add_argument("--vendor")
    a.add_argument("--account")
    a.add_argument("--by")
    a.add_argument("--on", help="YYYY-MM-DD")
    args = parser.parse_args(argv)
    if args.command == "accounts" and ((args.action in ("import", "paid") and not args.file) or (args.action == "verify" and not (args.vendor and args.account and args.by)) or (args.action == "paid" and not args.on)):
        parser.error("accounts import|paid need FILE (paid also --on); accounts verify needs --vendor --account --by")
    wire()
    code = asyncio.run(check(args.tenant, args.file, flagged=args.flagged) if args.command == "check" else accounts(args))
    sys.exit(code)


if __name__ == "__main__":
    main()
