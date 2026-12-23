"""The demo's data and its made-up bank (docs/DEMO.md): `make finance-demo-files`, `finance-demo-accounts`, `finance-demo-bank`.

A demo of a payment control needs a bank that pays what a run asked for and, once, something it did not. This makes both, from one place, so every number on the screen comes from the same data:

- `files OUT_DIR` writes the vendor list and the bill export for the demo client (three vendors, PayStream among them: the vendor the mail demo's "we are changing our bank account" email is from; the bill export is shaped like a real one, read with FINANCE_DROP_FORMAT=de).
- `accounts --tenant T` records the accounts those vendors were last paid on (what a firm's payment history gives; an operator's act, never the agent's).
- `bank [RUN.xml] --out statement.sta` reads the bank file a payment run wrote (left out: the one run in the drop folder's outbox) and writes the MT940 statement a bank would send for it: one money-out line per payment, carrying the run's reference in the
  remittance text and the payee's account as a real bank does, with each payee in the capitals a bank prints, plus any `--outside "Vendor=amount=memo"` payment nobody asked for, and, with `--redirect "Vendor=IBAN"`, a run payment that the bank
  sent to another account than the run asked for (the thing a name match cannot see). It foots by construction and the importer checks that it does.
- `statement` is `bank` then `drop` for demo steps 5 and 5b: the statement for the run in the outbox, with the payment nobody asked for and one of the run's payments sent to another account, dropped alone. One statement, because the books refuse a second, different one for the same account and day.
- `drop PATH` puts the files in a directory (or the one file named) in the drop folder's inbox (the object store), where the finance jobs container picks them up; the console does the same by hand. The phone swap, `vendors-moved.csv`
  (DEMO.md "1b"), is taken only when named (`make finance-demo-swap`): in a directory it would sort before `vendors.csv` and be the baseline, so the swap would never be seen.

Nothing here is a bank, a vendor or a real account: the names, numbers and IBANs are invented (the IBANs are the published test numbers).
"""
import argparse
import asyncio
import re
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from app.bootstrap import wire
from app.core.config import settings
from app.domains.finance.rules.payment_files import parse_batch
from app.domains.finance.rules.payment_screen import normalize_account

TENANT = "ecorp"  # the mail demo's tenant (scenarios/mail/personas.yaml, `organization`): the watcher, the finance jobs, the people and the ledger must agree
CURRENCY = "EUR"
SWAP_FILE = "vendors-moved.csv"  # the vendor list with PayStream's phone replaced: step 1b of the fraud, dropped on its own (the docstring says why)
ACCOUNT_IBAN = "DE02120300000000202051"  # the client's own account, the one the demo pays from (FINANCE_PAYER_ACCOUNTS=EUR=DE02120300000000202051)

# vendor, the name its bills carry, the names a bank may print, phone, email, the account it was last paid on
VENDORS = (
    ("PayStream", "PayStream Ltd", "+44 20 7946 0100", "accounts@paystream.example", "DE89370400440532013000"),
    ("Marlowe Print", "Marlowe Print GmbH", "+49 30 5557 0101", "ar@marlowe-print.example", "GB82WEST12345698765432"),
    ("Hollis Freight", "Hollis Freight SA", "+33 1 5555 0102", "billing@hollis-freight.example", "FR1420041010050500013M02606"),
)
# id, vendor, number, amount, issued, due. B-5003 is PayStream's first bill entered a second time, as the ERP lets happen, with the number written another way.
# B-4410 has no number (a bill keyed in before the invoice came), and is due after the run the demo asks for.
BILLS = (
    ("B-5001", "PayStream", "INV-5001", "1240.00", "2026-11-20", "2026-12-12"),
    ("B-5002", "PayStream", "INV-5002", "860.50", "2026-11-25", "2026-12-15"),
    ("B-5003", "PayStream", "5001", "1240.00", "2026-11-21", "2026-12-12"),
    ("B-7710", "Marlowe Print", "INV-7710", "420.00", "2026-11-27", "2026-12-14"),
    ("B-3302", "Hollis Freight", "INV-3302", "2300.00", "2026-11-22", "2026-12-10"),
    ("B-4410", "Hollis Freight", "", "615.00", "2026-11-28", "2026-12-31"),
)
# What a real export adds around the bills: a title above the header, a voided bill and a total line among the rows.
VOIDED = ("B-4999", "Marlowe Print", "INV-4999", "310.00", "2026-11-26", "", "Voided")
LAST_PAID = date(2026, 10, 15)
OUTSIDE_PAYMENT = "PayStream=1240.00=URGENT"  # step 5: someone paid PayStream by hand anyway
REDIRECTED_PAYMENT = "Marlowe Print=NL91ABNA0417164300"  # step 5b: the run's name and amount, another account (on the same statement as step 5's)
STATEMENT_FILE = Path("var/finance-demo/dec15.sta")  # only a name: the bank books on the day the run's file asked for


# The vendor list again, with PayStream's phone replaced: dropped before the forged email, it is the first step of the fraud (docs/DEMO.md, "1b"; pattern 196).
MOVED_PHONES = {"PayStream": "+44 20 7946 0999"}


def vendors_csv(*, moved: bool = False) -> str:
    rows = ["Vendor,Company,Phone,Email", *(f'"{v}","{company}","{MOVED_PHONES.get(v, phone) if moved else phone}","{email}"' for v, company, phone, email, _ in VENDORS)]
    return "\n".join(rows) + "\n"


def _de(amount: str) -> str:
    """`1240.00` as a German export writes it: `1.240,00`."""
    whole, _, cents = amount.partition(".")
    return f"{int(whole):,}".replace(",", ".") + "," + cents


def _de_date(day: str) -> str:
    return f"{day[8:]}.{day[5:7]}.{day[:4]}" if day else ""


def bills_csv() -> str:
    """The ERP's bill export as a QuickBooks-style report writes it for a German client: a title above the header, `dd.mm.yyyy` dates, `1.240,00` amounts, a voided bill and a total line among the bills.
    Read with `FINANCE_DROP_FORMAT=de`. The problems are real ones (pattern 192): the same bill twice with its number and its vendor written differently, a bill with no number, rows that are not bills."""
    def row(bill: tuple[str, ...], status: str = "Open") -> str:
        id_, vendor, number, amount, issued, due, *_ = (*bill, "")
        return ",".join(f'"{c}"' for c in (id_, _de_date(issued), "Bill", number, vendor, _de_date(due), _de(amount), status))

    live = sum(Decimal(b[3]) for b in BILLS)
    rows = [
        "Bills and credits by vendor,,,,,,,",
        '"As of 1 December 2026",,,,,,,',
        ",,,,,,,",
        "Transaction ID,Date,Type,Num,Vendor,Due Date,Amount,Status",
        *(row(bill) for bill in BILLS),
        row(VOIDED[:6], VOIDED[6]),
        f'Total,,,,,,"{_de(f"{live:.2f}")}",',
    ]
    return "\n".join(rows) + "\n"


def accounts() -> list[tuple[str, str, date | None]]:
    """`(vendor, account, last paid)` as `usecases.import_vendor_accounts` takes them."""
    return [(vendor, normalize_account(iban), LAST_PAID) for vendor, _, _, _, iban in VENDORS]


def _mt940_field(text: str, size: int = 27) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def _comma(amount: Decimal) -> str:
    return f"{amount:.2f}".replace(".", ",")


Payment = tuple[str, Decimal, str, str]  # payee, amount, remittance text, the payee's account as the bank prints it (empty: the bank prints none)


def bank_statement(payments: Sequence[Payment | tuple[str, Decimal, str]], *, day: date, opening: Decimal = Decimal("25000.00"), account: str = ACCOUNT_IBAN) -> str:
    """The MT940 statement a bank would send for `day`: `(payee, amount, remittance text, payee account)` money out, each as a German `?NN` line (the layout the reader already takes; `?31` is the
    other side's account). The closing balance is the opening less what went out, so the statement foots, and a statement that did not foot would be refused by the importer, which is the point of it."""
    opened = day - timedelta(days=1)
    lines = [":20:DEMOBANK", f":25:{account[4:12]}/{account[12:]}", ":28C:0/1", f":60F:C{opened:%y%m%d}{CURRENCY}{_comma(opening)}"]
    total = Decimal(0)
    for n, (payee, amount, remittance, *rest) in enumerate(payments, start=1):
        total += amount
        purpose = _mt940_field(f"SVWZ+{remittance}")
        other = f"?30COBADEFF?31{rest[0]}" if rest and rest[0] else ""
        sub = ["?00ONLINE-UEBERWEISUNG", "?20EREF+NOTPROVIDED", *(f"?{21 + i}{part}" for i, part in enumerate(purpose[:8])), other, f"?32{payee[:27].upper()}"]
        lines += [f":61:{day:%y%m%d}{day:%m%d}D{_comma(amount)}NTRFNONREF", f":86:{100 + n}" + "".join(sub)]
    lines += [f":62F:C{day:%y%m%d}{CURRENCY}{_comma(opening - total)}", "-"]
    return "\n".join(lines) + "\n"


def payments_of_run(raw: bytes) -> list[Payment]:
    """The payments a run's bank file asked for, as the bank would book them: `(payee, amount, remittance text, account)`. Read back through the same reader the screen uses."""
    lines, unread = parse_batch("run.xml", raw)
    if unread:
        raise ValueError(f"the run file has {len(unread)} row(s) the reader could not use")
    return [(ln.payee, ln.amount, ln.reference, normalize_account(ln.account)) for ln in lines]


_EXECUTION_DAY = re.compile(rb"<ReqdExctnDt>(\d{4}-\d{2}-\d{2})</ReqdExctnDt>")


def execution_day(raw: bytes) -> date:
    """The day a run's bank file asks the bank to execute it (`ReqdExctnDt`), which is the day a bank books its payments. The run chooses it (the next business day from the day it was prepared), so a
    statement dated by hand is right on one calendar day only: on any other the run's payments are not traced to the run, and the demo reports three payments nobody asked for."""
    found = _EXECUTION_DAY.search(raw)
    if found is None:
        raise ValueError("the run file has no requested execution date (`ReqdExctnDt`): is it a pain.001 file? Give --day.")
    return date.fromisoformat(found.group(1).decode())


def parse_outside(entries: Sequence[str]) -> list[Payment]:
    """A payment nobody asked for: `Vendor=amount=memo`, and the account it went to as a fourth part when the demo wants the bank to print one (`Vendor=amount=memo=IBAN`)."""
    out: list[Payment] = []
    for entry in entries:
        payee, _, rest = entry.partition("=")
        amount, _, tail = rest.partition("=")
        memo, _, account = tail.partition("=")
        if not payee.strip() or not amount.strip():
            raise SystemExit(f'--outside takes "Vendor=amount=memo": {entry!r} is not that')
        out.append((payee.strip(), Decimal(amount), memo.strip() or "URGENT", normalize_account(account)))
    return out


def redirect(payments: Sequence[Payment], entries: Sequence[str]) -> list[Payment]:
    """The payments with the named payees' accounts replaced: `Vendor=IBAN`, where the vendor is how the payee's name begins (the run file carries the legal name, "Marlowe Print GmbH"). A name that
    begins no payee is refused, so a typo is not a demo that quietly redirects nothing."""
    wanted: list[tuple[str, str]] = []
    for entry in entries:
        name, _, account = entry.partition("=")
        if not name.strip() or not account.strip():
            raise SystemExit(f'--redirect takes "Vendor=IBAN": {entry!r} is not that')
        wanted.append((name.strip().casefold(), normalize_account(account)))
    for name, _ in wanted:
        if not any(p[0].casefold().startswith(name) for p in payments):
            raise SystemExit(f"--redirect names {name!r}, and no payment in the file is to a payee that begins so")
    return [(payee, amount, remittance, next((a for n, a in wanted if payee.casefold().startswith(n)), account)) for payee, amount, remittance, account in payments]


def write_files(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in (("vendors.csv", vendors_csv()), ("bills.csv", bills_csv()), (SWAP_FILE, vendors_csv(moved=True))):
        path = out_dir / name
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


async def record_accounts(tenant: str) -> tuple[int, list[str]]:
    """`(recorded, refused)`. A vendor the books do not have is refused (a typo cannot start a vendor), and the vendors come with the vendor list: record the accounts after it is read, not before."""
    from app.domains.finance import usecases

    wire()
    return await usecases.import_vendor_accounts(tenant, accounts())


def outbox_run_file() -> bytes:
    """The payment run's bank file, read from the drop folder's outbox, so the step after the run needs no download from the console. Exactly one: the store lists names and not times,
    so with several runs "the newest" would be a guess (`make finance-reset` empties the outbox, and a walk prepares one run)."""
    from app.ports.outbound import storage

    wire()
    store = storage.object_store.get()
    keys = [key for key in store.list_keys(f"{settings.finance_drop_prefix.strip('/')}/outbox/") if key.endswith(".xml")]
    if len(keys) != 1:
        found = "no run file" if not keys else f"{len(keys)} run files ({', '.join(sorted(keys))})"
        raise SystemExit(f"the outbox holds {found}: prepare the payment run first (demo step 3), or name the file to use as the first argument.")
    return store.download_bytes(keys[0])


def write_statement(raw: bytes, out: Path, *, day: date | None, outside: Sequence[str], redirects: Sequence[str]) -> str:
    """The statement a bank would send for the run in `raw`, written to `out`: the run's payments, a payment sent to another account for each `redirects`, one nobody asked for for each `outside`."""
    try:
        booked = day or execution_day(raw)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    payments = redirect(payments_of_run(raw), redirects) + parse_outside(outside)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(bank_statement(payments, day=booked), encoding="utf-8")
    return f"{out}: {len(payments)} payment(s) out, {sum(p[1] for p in payments)} {CURRENCY}, booked on {booked}"


def drop_files(target: Path) -> list[str]:
    from app.ports.outbound import storage

    wire()
    store = storage.object_store.get()
    kinds = {"vendors.csv": "vendors", "bills.csv": "bills"}
    if target.is_file():
        kinds[SWAP_FILE] = "vendors"
    put = []
    for path in [target] if target.is_file() else sorted(target.iterdir()):
        kind = kinds.get(path.name) or ("statements" if path.suffix in {".sta", ".mt940"} else "batches" if path.name.startswith("batch") else None)  # a run's own bank file (`.xml`) is not dropped back as a batch
        if kind is None:
            continue
        key = f"{settings.finance_drop_prefix.strip('/')}/inbox/{kind}/{path.name}"
        store.upload_bytes(key, path.read_bytes())
        put.append(key)
    return put


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    files = sub.add_parser("files", help="write vendors.csv and bills.csv for the demo client")
    files.add_argument("out_dir", type=Path)
    acc = sub.add_parser("accounts", help="record the accounts the demo vendors were last paid on (needs Postgres)")
    acc.add_argument("--tenant", default=TENANT)
    bank = sub.add_parser("bank", help="write the statement a bank would send for a payment run, plus any payment nobody asked for")
    bank.add_argument("run_file", type=Path, nargs="?", help="the bank file a payment run wrote (pain.001); left out, the one run in the drop folder's outbox")
    bank.add_argument("--day", type=date.fromisoformat, help="the day the bank booked it, YYYY-MM-DD (default: the day the run's file asked the bank to execute it)")
    bank.add_argument("--outside", action="append", default=[], help='a payment no run asked for: "Vendor=amount=memo" (repeatable)')
    bank.add_argument("--redirect", action="append", default=[], help='a run payment the bank sent to another account: "Vendor=IBAN" (repeatable)')
    bank.add_argument("--out", type=Path, required=True)
    statement = sub.add_parser("statement", help="demo step 5: the statement for the run in the outbox with both findings on it, written and dropped into the inbox")
    statement.add_argument("--out", type=Path, default=STATEMENT_FILE)
    drop = sub.add_parser("drop", help="put the files in a directory, or one named file, into the drop folder's inbox (needs the object store)")
    drop.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    if args.command == "files":
        print("\n".join(str(p) for p in write_files(args.out_dir)))
    elif args.command == "accounts":
        recorded, refused = asyncio.run(record_accounts(args.tenant))
        print(f"{recorded} account(s) recorded for {args.tenant}")
        if refused:
            raise SystemExit("refused: " + "; ".join(refused) + "\nThe vendors come with the vendor list: `make finance-demo-drop`, wait until the drop folder's inbox is empty (about ten seconds), then run this again.")
    elif args.command == "bank":
        raw = args.run_file.read_bytes() if args.run_file else outbox_run_file()
        print(write_statement(raw, args.out, day=args.day, outside=args.outside, redirects=args.redirect))
    elif args.command == "statement":
        # Demo steps 5 and 5b in one statement: a bank does not restate a day it has closed (the store refuses other balances for the same account and day), so the two findings cannot be two statements.
        # Only that file goes into the inbox: a whole folder would send the old vendors.csv again, with the phone from before step 1b.
        print(write_statement(outbox_run_file(), args.out, day=None, outside=[OUTSIDE_PAYMENT], redirects=[REDIRECTED_PAYMENT]))
        print("\n".join(drop_files(args.out)))
    else:
        print("\n".join(drop_files(args.path)) or "nothing to drop")


if __name__ == "__main__":
    main()
