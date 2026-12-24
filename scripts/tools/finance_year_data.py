"""A made-up year of two bank accounts with the right answer for every line, written as the files banks send (MT940 in two dialects, camt.053, a US CSV with a running balance).

`finance_year` reads these files back through the same readers and rules it would use on a real year, so the year-long test exercises what a pilot would: the formats, the footing of
every statement, the joining of twelve of them end to end, and the matching over lines that cross month ends. It is synthetic and written by the same hand as the rules: a regression guard
at the scale of a year, **not an accuracy claim** (docs/FINANCE_CONTROL.md). The real measurement is the same command over a company's own files and its own answers.
"""
import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from html import escape as _html_escape

from app.domains.finance.rules.reconciliation import Direction, Invoice, Outcome
from app.domains.finance.rules.statements import month_bounds, period_of

SEED = 2026
YEAR = 2026
# vendor id -> (the names it appears under, the account (currency) it is paid from)
VENDORS: dict[str, tuple[tuple[str, ...], str]] = {
    "acme": (("Acme Corp", "ACME CORPORATION LTD", "ACME CORP US"), "main"),
    "initech": (("Initech Inc",), "main"),
    "umbrella": (("Umbrella Logistics",), "main"),
    "globex": (("Globex GmbH", "GLOBEX GERMANY"), "eur"),
    "vandelay": (("Vandelay Industries", "VANDELAY IND"), "eur"),
}
ACCOUNTS = {"main": ("USD", "USD-OPS-0001", Decimal("250000.00")), "eur": ("EUR", "DE89370400440532013000", Decimal("180000.00"))}  # label -> (currency, the file's name, opening)
FEE = Decimal("15.00")


def _text(value: str) -> str:
    """Element text for the camt.053 writer (the quotes stay: they are not special in text)."""
    return _html_escape(value, quote=False)


@dataclass(frozen=True)
class Planned:
    """A bank line as the bank books it, and the answer a person would give for it."""

    label: str
    day: date
    bank_id: str
    amount: Decimal
    direction: Direction
    memo: str
    payer: str
    answer: tuple[Outcome, tuple[str, ...]]

    @property
    def ledger_id(self) -> str:
        return self.bank_id if self.label == "main" else f"{self.label}:{self.bank_id}"


@dataclass(frozen=True)
class Month:
    label: str
    month: str
    opening: Decimal
    closing: Decimal
    lines: tuple[Planned, ...]


@dataclass(frozen=True)
class Year:
    invoices: list[Invoice]
    vendors: dict[str, tuple[str, ...]]
    months: list[Month]

    def truth(self) -> dict[str, tuple[Outcome, tuple[str, ...]]]:
        return {ln.ledger_id: ln.answer for m in self.months for ln in m.lines}


def build_year(seed: int = SEED) -> Year:
    rng = random.Random(seed)
    invoices: list[Invoice] = []
    planned: list[Planned] = []
    taken: set[tuple[str, Decimal]] = set()
    seq: defaultdict[str, int] = defaultdict(int)

    def pay(label: str, day: date, amount: Decimal, direction: Direction, memo: str, payer: str, answer: tuple[Outcome, tuple[str, ...]]) -> None:
        seq[label] += 1
        planned.append(Planned(label, day, f"{label[0].upper()}{seq[label]:06d}", amount, direction, memo, payer, answer))

    n = 0
    for month in range(1, 13):
        first, last = month_bounds(f"{YEAR}-{month:02d}")
        for k in range(24):
            n += 1
            vendor = list(VENDORS)[(n + k) % len(VENDORS)]
            names, label = VENDORS[vendor]
            while True:
                amount = Decimal(rng.randrange(20_000, 900_000)) / 100
                if (vendor, amount) not in taken:
                    taken.add((vendor, amount))
                    break
            currency = ACCOUNTS[label][0]
            number = f"INV-{YEAR}-{n:04d}"
            inv = Invoice(f"ERP-{n}", vendor, number, amount, currency)
            invoices.append(inv)
            issued = first + timedelta(days=rng.randrange(0, 15))
            paid_on = min(issued + timedelta(days=rng.randrange(5, 14)), last)
            payer = (names[0].upper(), names[-1], names[0])[n % len(names) if len(names) > 1 else 0]
            memo = (number, f"PMT {vendor.upper()} INV {n}", f"Payment for invoice #{n}", f"{YEAR}-{n:04d}")[n % 4]
            kind = k % 12
            if kind == 10:
                continue  # still open: nobody paid it
            if kind == 11:  # paid at the start of the next month; December's stays open
                if month == 12:
                    continue
                paid_on = first + timedelta(days=32)
                paid_on = paid_on.replace(day=rng.randrange(1, 6))
            if kind == 8:  # 2% short, the size of an early-payment discount: a part payment, the invoice stays open
                pay(label, paid_on, (amount * Decimal("0.98")).quantize(Decimal("0.01")), Direction.OUT, number, payer, (Outcome.PARTIAL, (inv.id,)))
                continue
            pay(label, paid_on, amount, Direction.OUT, number if kind == 7 else memo, payer, (Outcome.MATCHED, (inv.id,)))
            if kind == 9:  # paid twice, the second time with only the number
                pay(label, min(paid_on + timedelta(days=3), last), amount, Direction.OUT, f"{n}", payer, (Outcome.DUPLICATE, (inv.id,)))
        pay("main", last, FEE, Direction.OUT, "MONTHLY SERVICE FEE", "BANK", (Outcome.UNMATCHED, ()))  # a bank fee is nobody's invoice
        pay("eur", first + timedelta(days=9), Decimal("310.15"), Direction.IN, "refund?", "RANDOM TRADING LLC", (Outcome.UNMATCHED, ()))  # money in is a person's to place
        pay("main", first + timedelta(days=17), Decimal("777.00"), Direction.OUT, "round sum", "RANDOM TRADING LLC", (Outcome.UNMATCHED, ()))  # nobody we know

    months: list[Month] = []
    for label, (_, _, opening) in ACCOUNTS.items():
        balance = opening
        for month in range(1, 13):
            key = f"{YEAR}-{month:02d}"
            lines = tuple(sorted((p for p in planned if p.label == label and period_of(p.day) == key), key=lambda p: (p.day, p.bank_id)))
            closing = balance + sum((p.amount if p.direction is Direction.IN else -p.amount for p in lines), Decimal(0))
            months.append(Month(label, key, balance, closing, lines))
            balance = closing
    return Year(invoices, {v: names for v, (names, _) in VENDORS.items()}, months)


# ---- the files a bank would send ---------------------------------------------------------------------------------------------------------------------------------------------


def _swift(amount: Decimal) -> str:
    return f"{amount:.2f}".replace(".", ",")


def _mark(opening: Decimal) -> str:
    return f"{'C' if opening >= 0 else 'D'}"


def _chunks(text: str, size: int = 27) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def _mt940(m: Month, *, german: bool) -> bytes:
    currency, account, _ = ACCOUNTS[m.label]
    first, last = month_bounds(m.month)
    out = [":940:", f":20:{m.label.upper()}{m.month.replace('-', '')}", f":25:{account}", f":28C:{int(m.month[5:]):05d}/001", f":60F:{_mark(m.opening)}{(first - timedelta(days=1)):%y%m%d}{currency}{_swift(abs(m.opening))}"]
    for ln in m.lines:
        out.append(f":61:{ln.day:%y%m%d}{ln.day:%m%d}{'C' if ln.direction is Direction.IN else 'D'}{_swift(ln.amount)}NTRFNONREF//{ln.bank_id}")
        if german:
            parts = "".join(f"?{20 + i}{chunk}" for i, chunk in enumerate(_chunks(ln.memo)[:10]))
            names = _chunks(ln.payer)
            out.append(f":86:166?00{'GUTSCHRIFT' if ln.direction is Direction.IN else 'UEBERWEISUNG'}?10931{parts}?32{names[0]}" + (f"?33{names[1]}" if len(names) > 1 else ""))
        else:
            out.append(f":86:/TRTP/SEPA OVERBOEKING/IBAN/NL02ABNA0123456789/BIC/ABNANL2A/NAME/{ln.payer}/REMI/USTD//{ln.memo}/EREF/NOTPROVIDED")
    out += [f":62F:{_mark(m.closing)}{last:%y%m%d}{currency}{_swift(abs(m.closing))}", "-"]
    return ("\n".join(out) + "\n").encode()


def _camt053(m: Month) -> bytes:
    currency, account, _ = ACCOUNTS[m.label]
    first, last = month_bounds(m.month)

    def bal(code: str, amount: Decimal, day: date) -> str:
        return (
            f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp><Amt Ccy=\"{currency}\">{abs(amount):.2f}</Amt>"
            f"<CdtDbtInd>{'CRDT' if amount >= 0 else 'DBIT'}</CdtDbtInd><Dt><Dt>{day}</Dt></Dt></Bal>"
        )

    entries = "".join(
        f'<Ntry><NtryRef>{i}</NtryRef><Amt Ccy="{currency}">{ln.amount:.2f}</Amt><CdtDbtInd>{"CRDT" if ln.direction is Direction.IN else "DBIT"}</CdtDbtInd><Sts>BOOK</Sts>'
        f'<BookgDt><Dt>{ln.day}</Dt></BookgDt><AcctSvcrRef>{ln.bank_id}</AcctSvcrRef><NtryDtls><TxDtls><RltdPties><{"Dbtr" if ln.direction is Direction.IN else "Cdtr"}>'
        f'<Nm>{_text(ln.payer)}</Nm></{"Dbtr" if ln.direction is Direction.IN else "Cdtr"}></RltdPties><RmtInf><Ustrd>{_text(ln.memo)}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>'
        for i, ln in enumerate(m.lines, start=1)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><GrpHdr><MsgId>M</MsgId></GrpHdr><Stmt>'
        f"<Id>{m.label.upper()}{m.month}</Id><Acct><Id><IBAN>{account}</IBAN></Id><Ccy>{currency}</Ccy></Acct>{bal('OPBD', m.opening, first)}{bal('CLBD', m.closing, last)}{entries}"
        "</Stmt></BkToCstmrStmt></Document>"
    ).encode()


def _csv_us(m: Month, *, newest_first: bool) -> bytes:
    first, last = month_bounds(m.month)
    rows, balance = [], m.opening
    for ln in m.lines:
        balance += ln.amount if ln.direction is Direction.IN else -ln.amount
        signed = ln.amount if ln.direction is Direction.IN else -ln.amount
        rows.append(f'{ln.day:%m/%d/%Y},"{ln.payer} {ln.memo}","{signed:,.2f}","{balance:,.2f}",{ln.bank_id}')
    header = [
        "Description,,Summary Amt.", f'Beginning balance as of {first:%m/%d/%Y},,"{m.opening:,.2f}"', f'Ending balance as of {last:%m/%d/%Y},,"{m.closing:,.2f}"', "",
        "Date,Description,Amount,Running Bal.,Transaction ID",
    ]  # fmt: skip
    return ("\n".join(header + (rows[::-1] if newest_first else rows)) + "\n").encode()


def statement_files(year: Year) -> list[tuple[str, bytes]]:
    """`(file name, bytes)` for each account and month, in a different format by account and month so a year exercises all of them."""
    files = []
    for m in year.months:
        number = int(m.month[5:])
        if m.label == "main":
            name, raw = (f"{m.month}-main.sta", _mt940(m, german=True)) if number % 2 else (f"{m.month}-main.csv", _csv_us(m, newest_first=number % 4 == 0))
        else:
            name, raw = (f"{m.month}-eur.sta", _mt940(m, german=False)) if number % 3 == 0 else (f"{m.month}-eur.xml", _camt053(m))
        files.append((name, raw))
    return files
