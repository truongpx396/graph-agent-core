"""Reading a bank's statement file into a `Statement` and its `BankLine`s: MT940 (SWIFT), camt.053 (ISO 20022) or a bank's CSV.

A reader reports what it read and what it could not, repairs nothing and guesses no sign. What makes a reading trustworthy is not here but in `statements.statement_refusal`: the
file's own opening and closing balances must equal the lines' movement exactly, so a direction read the wrong way, a line left out or an amount misread is a statement that does not
foot, and it is sent back whole. That is why the readers take a bank's own convention at its word (an MT940 `RD` is money in, a camt `CRDT` is money in) and why a CSV with one signed
amount column must be told which sign is money out (`CsvOptions.negative_is`): the same sign means opposite things on different banks, and a person should not learn it from a refusal.

Standard library and `xml_read` only.
"""
import csv
import io
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from app.core import xml_read
from app.domains.finance.rules.payment_screen import normalize_account
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Direction,
    RowError,
    SourceFormat,
    parse_amount,
    parse_date,
)
from app.domains.finance.rules.statements import Statement

MAX_BYTES = 50_000_000
MAX_LINES = 200_000  # a statement for a person's close; more is an export of the ledger, not a statement

_ISO = SourceFormat(date="%Y-%m-%d", decimal=".", thousands="")
_SWIFT = SourceFormat(date="%y%m%d", decimal=",", thousands="")


class StatementFileError(ValueError):
    """The file as a whole cannot be read as a statement; the message is for the person."""


@dataclass(frozen=True)
class ParsedStatement:
    """One statement as the file wrote it. `account` is the file's own name for the account (an IBAN, a number): the ledger's label for it is the importer's to choose (`for_ledger`)."""

    account: str
    currency: str
    start: date
    end: date
    opening: Decimal
    closing: Decimal
    lines: tuple[BankLine, ...]
    unread: tuple[tuple[str, str], ...] = ()  # (where, why): a statement with one is not imported
    notes: tuple[str, ...] = ()  # what was left out on purpose and said so (a zero entry, an entry not yet booked)

    def for_ledger(self, label: str) -> tuple[Statement, list[BankLine]]:
        """The statement and its lines under the ledger's name for the account. A line's id is the bank's own, qualified by the label for any account but `main`
        (two accounts of one bank number their lines alike)."""
        prefix = "" if label == "main" else f"{label}:"
        lines = [replace(ln, id=prefix + ln.id, account=label) for ln in self.lines]
        return Statement(label, self.currency, self.start, self.end, self.opening, self.closing), lines


@dataclass(frozen=True)
class CsvOptions:
    """What a CSV does not say about itself. A bank's CSV has no account, usually no currency, and no balances unless it has a running-balance column."""

    fmt: SourceFormat
    account: str
    currency: str
    negative_is: Direction | None = None  # the sign of a single amount column: which way a negative amount moved money
    opening: Decimal | None = None
    closing: Decimal | None = None
    start: date | None = None
    end: date | None = None


def _guard(size: int, count: int) -> None:
    if size > MAX_BYTES:
        raise StatementFileError(f"the file is {size:,} bytes; a statement is at most {MAX_BYTES:,}")
    if count > MAX_LINES:
        raise StatementFileError(f"the file has {count:,} lines; a statement is at most {MAX_LINES:,}")


def _dedupe(lines: list[BankLine]) -> tuple[BankLine, ...]:
    """Two lines the bank gave one id (`NONREF` on a whole statement) keep it with a number after, in file order: the same file always makes the same ids."""
    total, seen = Counter(ln.id for ln in lines), Counter[str]()
    out = []
    for ln in lines:
        if total[ln.id] > 1:
            seen[ln.id] += 1
            ln = replace(ln, id=f"{ln.id}#{seen[ln.id]}")
        out.append(ln)
    return tuple(out)


def _start(opening_day: date, lines: Sequence[BankLine]) -> date:
    return min([opening_day, *(ln.posted for ln in lines)])  # the days as the file states them; a line before the opening date is a line the file placed there


# ---- MT940 -------------------------------------------------------------------------------------------------------------------------------------------------------------------

_ENVELOPE = re.compile(r"\{4:\s*(.*?)\s*-\s*\}", re.DOTALL)
_TAG = re.compile(r"^:(\d{2}[A-Z]?|[A-Z]{2}):(.*)$")  # two capitals is a bank's own tag (Sberbank's :NS:): it is read as a tag and ignored, so its text is not glued to the account before it
_BALANCE = re.compile(r"^([CD])(\d{6})([A-Z]{3})(\d[\d,]*)$")
_ENTRY = re.compile(r"^(\d{6})(?:(\d{4})|\s{4})?(R?[CD])([A-Z])?(\d[\d,]*)[NSF]([A-Z0-9 ]{3})(.*)$")  # the entry date may be four blanks (Citi), the type code starts with N, S or F and may hold blanks (PostFinance, Sberbank)
_KEY = r"/(?!USTD/|STRD/|SCOR/)[A-Z]{4}/"  # a SWIFT structured field's tag (/NAME/, /REMI/, /TRTP/, /EREF/ ...): any four capitals between slashes, because every bank adds its own; USTD, STRD and SCOR are the remittance's own kinds
_SEPA_PURPOSE = re.compile(r"SVWZ\+(.*?)(?=(?:EREF|KREF|MREF|CRED|DEBT|COAM|OAMT|ABWA|ABWE|IBAN|BIC)\+|$)")  # the German SEPA text key: the payer's own remittance text after SVWZ+


@dataclass
class _Block:
    ref: str
    account: str = ""
    opening: tuple[str, date, str, Decimal] | None = None  # (tag, day, currency, signed amount)
    closing: tuple[str, date, str, Decimal] | None = None
    entries: list[list[str]] | None = None  # [[:61: value, :86: value]]

    def __post_init__(self) -> None:
        self.entries = []


def _mt_tags(text: str) -> list[tuple[str, str]]:
    body = "\n".join(_ENVELOPE.findall(text)) or text
    tags: list[list[str]] = []
    continuing = False
    for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = _TAG.match(line)
        if match:
            tags.append([match.group(1), match.group(2)])
            continuing = True
        elif line.strip() in ("-", "-}") or re.match(r"^:\d{3}:$", line.strip()):
            continuing = False  # the end of a message, or the `:940:` line a bank writes before each statement: neither belongs to the tag before it
        elif continuing and line.strip():
            tags[-1][1] += "\n" + line  # a continuation line: kept exactly, the bank's own line breaks are part of how a name or a reference was cut
    return [(tag, value) for tag, value in tags]


def _mt_balance(value: str, what: str) -> tuple[date, str, Decimal]:
    match = _BALANCE.match("".join(value.split("\n")).strip())
    if not match:
        raise StatementFileError(f"the {what} balance {value.strip()!r} is not an MT940 balance (C or D, a date, a currency, an amount)")
    sign, day, currency, amount = match.groups()
    try:
        money = parse_amount(amount, currency, _SWIFT, allow_zero=True)
        return parse_date(day, _SWIFT), currency, money if sign == "C" else -money
    except RowError as exc:
        raise StatementFileError(f"the {what} balance {value.strip()!r}: {exc}") from None


def _entry_date(value_day: date, mmdd: str) -> date:
    """The booking date of a line is month and day only; the year is the value date's, moved by one across a new year."""
    try:
        booked = date(value_day.year, int(mmdd[:2]), int(mmdd[2:]))
        if booked - value_day > timedelta(days=180):
            booked = booked.replace(year=booked.year - 1)
        elif value_day - booked > timedelta(days=180):
            booked = booked.replace(year=booked.year + 1)
        return booked
    except ValueError:
        raise RowError(f"entry date {mmdd!r} is not a day") from None


_ACCOUNT_SHAPE = re.compile(r"(?=[A-Z0-9]*\d)[A-Z0-9]{5,34}")  # letters and digits, at least one digit: "KEINE ANGABE" is a bank saying nothing, not an account


def _other_account(raw: str) -> str:
    """The account a bank printed for the other side of a line, normalized (docs/TOOL_PATTERNS.md 200). Empty when what is there is not shaped like an account: banks put a name, a code or a
    masked number in the same places, and an account that was not read is better than one that was made up."""
    text = normalize_account(raw)
    return text if _ACCOUNT_SHAPE.fullmatch(text) else ""


def _mt_details(info: str) -> tuple[str, str, str]:
    """`(counterparty, memo, counterparty account)` from a line's `:86:`. The text is the bank's, cut into lines of its own length, and is put back together as the standard says: no separator
    (a cut can fall inside an invoice number). Three shapes are read: German `?NN` subfields, SWIFT `/KEY/` tags, and free text (which names no counterparty)."""
    flat = "".join(info.split("\n"))
    if re.match(r"^\d{3}\?\d{2}", flat) or flat.startswith("?00"):
        parts = re.split(r"\?(\d{2})", flat)
        sub = {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}
        memo = "".join(sub.get(f"{n}", "") for n in (*range(20, 30), *range(60, 64)))
        purpose = _SEPA_PURPOSE.search(memo)
        return (sub.get("32", "") + sub.get("33", "")).strip(), (purpose.group(1) if purpose else memo).strip(), _other_account(sub.get("31", ""))
    if re.match(rf"^{_KEY}", flat):
        name = re.search(rf"/NAME/(.*?)(?={_KEY}|$)", flat)
        remi = re.search(rf"/REMI/(.*?)(?={_KEY}|$)", flat)
        memo = re.sub(r"^/?(?:USTD|STRD)/+", "", remi.group(1)).strip(" /") if remi else ""
        cntp = re.search(rf"/CNTP/(.*?)(?={_KEY}|$)", flat)  # ING names the counterparty as /CNTP/<iban>/<bic>/<name>/<city>
        party = name.group(1).strip(" /") if name else (cntp.group(1).split("/")[2].strip() if cntp and cntp.group(1).count("/") >= 2 else "")
        return party, memo, _other_account(cntp.group(1).split("/")[0]) if cntp else ""
    return "", flat.strip(), ""


def _mt_blocks(tags: Sequence[tuple[str, str]]) -> list[_Block]:
    blocks: list[_Block] = []
    current: _Block | None = None
    for tag, value in tags:
        if tag == "20":
            current = _Block(ref=value.strip())
            blocks.append(current)
        elif current is None:
            continue
        elif tag == "25":
            current.account = "".join(value.split("\n")).strip()
        elif tag in ("60F", "60M"):
            current.opening = (tag, *_mt_balance(value, "opening"))
        elif tag in ("62F", "62M"):
            current.closing = (tag, *_mt_balance(value, "closing"))
        elif tag == "61" and current.entries is not None:
            current.entries.append([value, ""])
        elif tag == "86" and current.entries and current.closing is None:  # an :86: after the closing balance is about the statement, not about its last line
            last = current.entries[-1]
            last[1] = f"{last[1]}\n{value}" if last[1] else value  # some banks (Rabobank) send one :86: per line of narrative
    return blocks


def _merge_pages(blocks: list[_Block]) -> list[_Block]:
    """A long statement is sent in pages: each ends with an intermediate closing (`62M`) and the next opens with an intermediate opening (`60M`) at the same amount. They are one statement."""
    merged: list[_Block] = []
    for block in blocks:
        last = merged[-1] if merged else None
        if last and last.closing and block.opening and last.closing[0] == "62M" and block.opening[0] == "60M" and last.account == block.account:
            if last.closing[3] != block.opening[3]:
                raise StatementFileError(f"statement {block.ref} opens at {block.opening[3]} but the page before it closed at {last.closing[3]}: a page is missing")
            if last.entries is not None and block.entries is not None:
                last.entries.extend(block.entries)
            last.closing = block.closing
        else:
            merged.append(block)
    return merged


def _mt_statement(block: _Block) -> ParsedStatement:
    if not block.account:
        raise StatementFileError(f"statement {block.ref}: no account (:25:)")
    if block.opening is None or block.closing is None:
        raise StatementFileError(f"statement {block.ref} ({block.account}): no opening (:60F:) and closing (:62F:) balance, so it cannot be checked")
    _, opening_day, currency, opening = block.opening
    _, closing_day, closing_currency, closing = block.closing
    if currency != closing_currency:
        raise StatementFileError(f"statement {block.ref} ({block.account}) opens in {currency} but closes in {closing_currency}")
    lines: list[BankLine] = []
    unread: list[tuple[str, str]] = []
    notes: list[str] = []
    for n, (entry, info) in enumerate(block.entries or [], start=1):
        where = f"line {n} of statement {block.ref}"
        head = entry.split("\n")[0].strip()
        match = _ENTRY.match(head)
        if not match:
            unread.append((where, f"{head!r} is not an MT940 statement line (:61:)"))
            continue
        value_day, entry_day, mark, _fund, amount, _kind, rest = match.groups()
        try:
            value_date = parse_date(value_day, _SWIFT)
            posted = _entry_date(value_date, entry_day) if entry_day else value_date
            money = parse_amount(amount, currency, _SWIFT, allow_zero=True)
        except RowError as exc:
            unread.append((where, str(exc)))
            continue
        if money == 0:
            notes.append(f"{where}: a zero amount, no money moved, left out")
            continue
        owner_ref, _, bank_ref = rest.partition("//")
        ident = bank_ref.strip() or ("" if owner_ref.strip().upper() in ("", "NONREF") else owner_ref.strip())
        counterparty, memo, other_account = _mt_details(info)
        # C credit and RD (reversal of a debit) are money in; D debit and RC (reversal of a credit) money out. A wrong reading here is a statement that does not foot.
        direction = Direction.IN if mark in ("C", "RD") else Direction.OUT
        lines.append(BankLine(ident or f"{closing_day:%Y%m%d}-{n:04d}", posted, money, currency, memo, counterparty, direction, block.account, other_account))
    return ParsedStatement(block.account, currency, _start(opening_day, lines), closing_day, opening, closing, _dedupe(lines), tuple(unread), tuple(notes))


def parse_mt940(text: str) -> list[ParsedStatement]:
    _guard(len(text.encode()), text.count("\n"))
    blocks = _merge_pages(_mt_blocks(_mt_tags(text)))
    if not blocks:
        raise StatementFileError("no statement (:20: ... :62F:) in the file: it is not an MT940 file")
    return [_mt_statement(block) for block in blocks]


# ---- camt.053 ----------------------------------------------------------------------------------------------------------------------------------------------------------------


def _camt_day(node: xml_read.Node | None) -> date | None:
    """A date element holds `Dt` (a day) or `DtTm` (a moment): the day is the first ten characters of either. Some software writes the day straight in the element (openpetra's test file), so that is read too."""
    raw = xml_read.text(xml_read.first(node, "Dt")) or xml_read.text(xml_read.first(node, "DtTm"))
    if not raw and node is not None and len(node) == 0:
        raw = xml_read.text(node)
    return parse_date(raw[:10], _ISO) if raw else None


def _camt_balance(bal: xml_read.Node, where: str) -> tuple[date, str, Decimal]:
    amount = xml_read.first(bal, "Amt")
    currency = amount.get("Ccy", "") if amount is not None else ""
    try:
        money = parse_amount(xml_read.text(amount), currency, _ISO, allow_zero=True)
        day = _camt_day(xml_read.first(bal, "Dt"))
    except RowError as exc:
        raise StatementFileError(f"{where}: a balance is unreadable: {exc}") from None
    if day is None:
        raise StatementFileError(f"{where}: a balance has no date")
    return day, currency, -money if xml_read.text(xml_read.first(bal, "CdtDbtInd")) == "DBIT" else money


def _party(tx: xml_read.Node, side: str) -> str:
    party = xml_read.first(xml_read.first(tx, "RltdPties"), side)
    return xml_read.text(xml_read.first(party, "Nm")) or xml_read.text(xml_read.first(party, "Pty", "Nm"))


def _party_account(tx: xml_read.Node, side: str) -> str:
    """The IBAN, or else the other account id, of the debtor or creditor (`side` is `Dbtr` or `Cdtr`) of one transaction."""
    acct = xml_read.first(xml_read.first(tx, "RltdPties"), f"{side}Acct", "Id")
    return _other_account(xml_read.text(xml_read.first(acct, "IBAN")) or xml_read.text(xml_read.first(acct, "Othr", "Id")))


def _camt_memo(ntry: xml_read.Node, txs: list[xml_read.Node]) -> str:
    per_tx: list[str] = []
    for tx in txs:
        parts = [xml_read.text(u) for u in xml_read.descendants(tx, "Ustrd")]
        strd = xml_read.first(tx, "RmtInf", "Strd")
        parts += [xml_read.text(xml_read.first(doc, "Nb")) for doc in xml_read.children(strd, "RfrdDocInf")]
        parts.append(xml_read.text(xml_read.first(strd, "CdtrRefInf", "Ref")))
        if not any(parts):
            parts = [xml_read.text(xml_read.first(tx, "AddtlTxInf"))]
        per_tx.append(" ".join(p for p in parts if p))
    memo = " | ".join(p for p in per_tx if p)
    return memo or xml_read.text(xml_read.first(ntry, "AddtlNtryInf"))


def _camt_statement(stmt: xml_read.Node) -> ParsedStatement:
    sid = xml_read.text(xml_read.first(stmt, "Id"))
    account = xml_read.text(xml_read.first(stmt, "Acct", "Id", "IBAN")) or xml_read.text(xml_read.first(stmt, "Acct", "Id", "Othr", "Id"))
    where = f"statement {sid or '?'}"
    if not account:
        raise StatementFileError(f"{where}: no account (Acct/Id/IBAN or Acct/Id/Othr/Id)")
    balances: dict[str, tuple[date, str, Decimal]] = {}
    for bal in xml_read.children(stmt, "Bal"):
        code = xml_read.text(xml_read.first(bal, "Tp", "CdOrPrtry", "Cd"))
        if code in ("OPBD", "PRCD", "CLBD") and code not in balances:
            balances[code] = _camt_balance(bal, where)
    opening_balance, closing_balance = balances.get("OPBD") or balances.get("PRCD"), balances.get("CLBD")
    if opening_balance is None or closing_balance is None:
        raise StatementFileError(f"{where} ({account}): no booked opening (OPBD) and closing (CLBD) balance, so it cannot be checked")
    opening_day, currency, opening = opening_balance
    closing_day, closing_currency, closing = closing_balance
    if currency != closing_currency:
        raise StatementFileError(f"{where} ({account}) opens in {currency} but closes in {closing_currency}")
    lines: list[BankLine] = []
    unread: list[tuple[str, str]] = []
    notes: list[str] = []
    for n, ntry in enumerate(xml_read.children(stmt, "Ntry"), start=1):
        spot = f"entry {n} of {where}"
        status = xml_read.text(xml_read.first(ntry, "Sts")) or xml_read.text(xml_read.first(ntry, "Sts", "Cd"))
        if status and status != "BOOK":
            notes.append(f"{spot}: {status}, not booked, so not in the booked balances: left out")
            continue
        try:
            amount = xml_read.first(ntry, "Amt")
            entry_currency = amount.get("Ccy", "") if amount is not None else ""
            money = parse_amount(xml_read.text(amount), entry_currency, _ISO, allow_zero=True)
            indicator = xml_read.text(xml_read.first(ntry, "CdtDbtInd"))
            if indicator not in ("CRDT", "DBIT"):
                raise RowError(f"credit/debit indicator {indicator!r} is neither CRDT nor DBIT")
            posted = _camt_day(xml_read.first(ntry, "BookgDt")) or _camt_day(xml_read.first(ntry, "ValDt"))
            if posted is None:
                raise RowError("no booking date")
        except RowError as exc:
            unread.append((spot, str(exc)))
            continue
        if money == 0:
            notes.append(f"{spot}: a zero amount, no money moved, left out")
            continue
        direction = Direction.IN if indicator == "CRDT" else Direction.OUT  # a reversal (RvslInd) is read as booked; a wrong reading is a statement that does not foot
        txs = list(xml_read.descendants(ntry, "TxDtls"))
        side = "Dbtr" if direction is Direction.IN else "Cdtr"
        names = [_party(tx, side) for tx in txs]
        counterparty = names[0] if names and len(set(names)) == 1 else ""  # a batch booking has no single counterparty
        accounts = {_party_account(tx, side) for tx in txs}
        other_account = accounts.pop() if len(accounts) == 1 else ""  # nor a single account
        ident = xml_read.text(xml_read.first(ntry, "AcctSvcrRef")) or xml_read.text(xml_read.first(ntry, "NtryRef"))
        ident = ident or (xml_read.text(xml_read.first(txs[0], "Refs", "AcctSvcrRef")) if txs else "")
        lines.append(BankLine(ident or f"{closing_day:%Y%m%d}-{n:04d}", posted, money, entry_currency, _camt_memo(ntry, txs), counterparty, direction, account, other_account))
    return ParsedStatement(account, currency, _start(opening_day, lines), closing_day, opening, closing, _dedupe(lines), tuple(unread), tuple(notes))


def parse_camt053(raw: bytes) -> list[ParsedStatement]:
    _guard(len(raw), len(re.findall(rb"<(?:\w+:)?Ntry[\s>]", raw)))
    try:
        root = xml_read.parse(raw)
    except (xml_read.XmlRefusedError, xml_read.XmlInvalidError) as exc:
        raise StatementFileError(str(exc)) from None
    statements = list(xml_read.descendants(root, "Stmt"))
    if not statements:
        raise StatementFileError("no statement (Stmt) in the file: it is not a camt.053 file")
    return [_camt_statement(stmt) for stmt in statements]


# ---- CSV ---------------------------------------------------------------------------------------------------------------------------------------------------------------------

# What banks call the columns of a statement export (Chase, Bank of America, Wise, Mercury, German and Dutch banks). The first name found is the column, except the memo, which joins every
# column of its kind (Wise has both a description and a payment reference). The names are the ones banks' own guides and exports use; a bank's column that is not here is a column this reader
# does not use, never a column it guesses at.
_COLUMNS: dict[str, tuple[str, ...]] = {
    "date": ("date", "booking_date", "posting_date", "posted_date", "posted", "post_date", "transaction_date", "completed_date", "started_date", "buchungstag", "datum", "value_date"),  # Revolut: completed (the booking) before started
    "amount": ("amount", "betrag", "value", "amt", "transaction_amount"),
    "debit": ("debit", "withdrawal", "withdrawals", "paid_out", "money_out", "debit_amount", "soll"),
    "credit": ("credit", "deposit", "deposits", "paid_in", "money_in", "credit_amount", "haben"),
    "direction": ("direction", "dr_cr", "debit_credit", "credit_debit", "cr_dr"),
    "counterparty": ("counterparty", "counterparty_name", "name", "merchant", "auftraggeber_beguenstigter", "beguenstigter_zahlungspflichtiger", "beg_nstigter_zahlungspflichtiger", "beneficiary_name"),  # the last two spellings of a Sparkasse export
    "payer": ("payer", "payer_name", "sender", "from"),
    "payee": ("payee", "payee_name", "beneficiary", "recipient", "to"),
    "counterparty_account": ("counterparty_iban", "counterparty_account", "beneficiary_iban", "beneficiary_account", "creditor_iban", "kontonummer_iban", "iban_beguenstigter", "iban_beg_nstigter"),  # Sparkasse: Kontonummer/IBAN
    "payer_account": ("payer_iban", "payer_account", "debtor_iban", "sender_iban", "sender_account"),
    "payee_account": ("payee_iban", "payee_account", "recipient_iban", "recipient_account"),
    "id": ("id", "transaction_id", "transferwise_id", "bank_reference", "bank_ref", "reference_id", "txn_id", "reference_number", "trace_number", "ref"),
    "balance": ("balance", "running_balance", "running_bal", "balance_after", "saldo"),
    "currency": ("currency", "ccy", "cur", "waehrung", "w_hrung"),
    "state": ("state", "status"),
}
_MEMO_COLUMNS = ("memo", "description", "narrative", "remittance", "transaction_details", "payment_reference", "reference", "additional_info", "verwendungszweck", "buchungstext")
CSV_PRESETS: dict[str, SourceFormat] = {
    "iso": SourceFormat(date="%Y-%m-%d", decimal=".", thousands=","),  # 2026-11-02, 1,234.50
    "us": SourceFormat(date="%m/%d/%Y", decimal=".", thousands=","),  # 11/02/2026, 1,234.50 (US banks)
    "us-short": SourceFormat(date="%m/%d/%y", decimal=".", thousands=","),  # 11/02/26, 1,234.50 (Chase card)
    "eu": SourceFormat(date="%d/%m/%Y", decimal=",", thousands="."),  # 02/11/2026, 1.234,50
    "eu-dash": SourceFormat(date="%d-%m-%Y", decimal=".", thousands=","),  # 02-11-2026, 1,234.50 (Wise)
    "uk": SourceFormat(date="%d/%m/%Y", decimal=".", thousands=","),  # 02/11/2026, 1,234.50 (British banks, councils' spend files, Monzo)
    "uk-short": SourceFormat(date="%d/%m/%y", decimal=".", thousands=","),  # 02/11/26, 1,234.50
    "de": SourceFormat(date="%d.%m.%Y", decimal=",", thousands="."),  # 02.11.2026, 1.234,50
    "de-short": SourceFormat(date="%d.%m.%y", decimal=",", thousands="."),  # 02.11.26, 1.234,50 (a Sparkasse export)
}
_NOT_BOOKED = {"pending", "reverted", "declined", "failed", "cancelled", "canceled", "rejected", "reserved", "vorgemerkt"}  # a state that says the money has not moved (Revolut, a German bank's "vorgemerkt")
TIME_OF_DAY = re.compile(r"[T\s]+\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*Z?$")  # "2024-06-09 11:58:22": the day is what a statement is kept by
_IN_WORDS, _OUT_WORDS = {"in", "credit", "cr", "c", "h"}, {"out", "debit", "dr", "d", "s"}  # H and S are Haben and Soll, a German bank's credit and debit
_HEADER_SEARCH_ROWS = 40  # an export may open with an account summary (Bank of America's does) before the row of column names


def _clean_name(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", header.strip().casefold()).strip("_")


def _csv_fields(cleaned: Sequence[str]) -> dict[str, int] | None:
    """Field to column index, when this row is a statement's header: it has a date and an amount (or a debit and a credit). None for any other row."""
    found: dict[str, int] = {}
    for field, names in _COLUMNS.items():
        for name in names:
            if name in cleaned:
                found[field] = cleaned.index(name)
                break
    return found if "date" in found and ("amount" in found or ("debit" in found and "credit" in found)) else None


def _find_header(rows: Sequence[Sequence[str]]) -> tuple[int, dict[str, int], list[int]]:
    for i, row in enumerate(rows[:_HEADER_SEARCH_ROWS]):
        cleaned = [_clean_name(h) for h in row]
        found = _csv_fields(cleaned)
        if found is not None:
            return i, found, [cleaned.index(name) for name in _MEMO_COLUMNS if name in cleaned]
    raise StatementFileError(f"no row of column names with a date and an amount (or a debit and a credit) in the first {_HEADER_SEARCH_ROWS} rows (the first row: {', '.join(c.strip() for c in rows[0])})")


def _signed(raw: str) -> tuple[bool, str]:
    """`(negative, magnitude text)`. A leading or trailing minus, or accounting brackets, mean negative; a currency sign and any space (a non-breaking one too) are not part of the number.
    The sign is stripped here and what it means is the caller's: it is a convention of the bank."""
    text = re.sub(r"[\s$€£¥]+", "", raw)
    negative = text.startswith("-") or text.endswith("-") or (text.startswith("(") and text.endswith(")"))
    return negative, text.strip("()+-")


def _csv_amount(cell: dict[str, str], options: CsvOptions, currency: str) -> tuple[Decimal, Direction]:
    fmt = options.fmt
    if "debit" in cell and "credit" in cell:
        debit = parse_amount(_signed(cell["debit"])[1] or "0", currency, fmt, allow_zero=True)
        credit = parse_amount(_signed(cell["credit"])[1] or "0", currency, fmt, allow_zero=True)
        if debit and credit:
            raise RowError("the row has both a debit and a credit")
        return (credit, Direction.IN) if credit else (debit, Direction.OUT)
    negative, magnitude = _signed(cell["amount"])
    money = parse_amount(magnitude or "0", currency, fmt, allow_zero=True)
    if cell.get("direction", "").strip():
        word = cell["direction"].strip().casefold()
        if word in _IN_WORDS:
            return money, Direction.IN
        if word in _OUT_WORDS:
            return money, Direction.OUT
        raise RowError(f"direction {cell['direction']!r} is not one of in, out, credit, debit")
    if options.negative_is is None:
        raise StatementFileError(
            "the amount column has a sign and no direction: say whether a negative amount is money out or money in (the same sign means opposite things on different banks)"
        )
    opposite = Direction.IN if options.negative_is is Direction.OUT else Direction.OUT
    return money, options.negative_is if negative else opposite


def _chain_break(pairs: Sequence[tuple[Decimal, Decimal]]) -> int | None:
    """The 1-based position of the first line whose running balance is not the one before plus its own movement; None when they all are."""
    for i in range(1, len(pairs)):
        if pairs[i][1] != pairs[i - 1][1] + pairs[i][0]:
            return i + 1
    return None


def parse_statement_csv(text: str, options: CsvOptions) -> ParsedStatement:
    _guard(len(text.encode()), text.count("\n"))
    text = text.lstrip("\ufeff")
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=";" if head.count(";") > head.count(",") else ",") if any(c.strip() for c in r)]
    if not rows:
        raise StatementFileError("the file is empty")
    header, cols, memo_cols = _find_header(rows)
    kept: list[tuple[BankLine, Decimal, Decimal | None]] = []  # the line, its signed movement, the running balance after it
    unread: list[tuple[str, str]] = []
    notes: list[str] = []
    for n, row in enumerate(rows[header + 1 :], start=1):
        cell = {field: (row[i] if i < len(row) else "") for field, i in cols.items()}
        if cell.get("state", "").strip().casefold() in _NOT_BOOKED:
            notes.append(f"row {n}: state {cell['state'].strip()!r}, not booked: left out")
            continue
        if not cell["date"].strip():  # pending rows of some banks (and Revolut's unfinished ones) have no booking date; if the bank counted them, the statement does not foot and is refused
            notes.append(f"row {n}: no booking date, so not booked yet: left out")
            continue
        try:
            currency = cell.get("currency", "").strip().upper() or options.currency
            money, direction = _csv_amount(cell, options, currency)
            if money == 0:
                notes.append(f"row {n}: a zero amount, no money moved, left out")
                continue
            balance = None
            if cell.get("balance", "").strip():
                negative, magnitude = _signed(cell["balance"])
                balance = parse_amount(magnitude, currency, options.fmt, allow_zero=True) * (-1 if negative else 1)
            posted = parse_date(TIME_OF_DAY.sub("", cell["date"].strip()), options.fmt)
        except RowError as exc:
            unread.append((f"row {n}", str(exc)))
            continue
        memo = " ".join(dict.fromkeys(row[i].strip() for i in memo_cols if i < len(row) and row[i].strip()))
        counterparty = cell.get("counterparty", "").strip() or cell.get("payer" if direction is Direction.IN else "payee", "").strip()  # Wise names the payer of money in and the payee of money out
        other_account = _other_account(cell.get("counterparty_account", "") or cell.get("payer_account" if direction is Direction.IN else "payee_account", ""))
        line = BankLine(cell.get("id", "").strip() or f"{posted:%Y%m%d}-{n:04d}", posted, money, currency, memo, counterparty, direction, options.account, other_account)
        kept.append((line, money if direction is Direction.IN else -money, balance))
    if not kept and not unread:
        raise StatementFileError("the file has no money movement")
    opening, closing = options.opening, options.closing
    chain_problem = ""
    if kept and not unread and all(balance is not None for _, _, balance in kept):
        pairs = [(move, balance) for _, move, balance in kept if balance is not None]
        broken = _chain_break(pairs)
        if broken is not None and _chain_break(pairs[::-1]) is None:
            kept, pairs, broken = kept[::-1], pairs[::-1], None  # a newest-first export
        if broken is not None:
            chain_problem = f"the running balance {pairs[broken - 1][1]} is not the one before plus this line's {pairs[broken - 1][0]}: a line is missing, doubled or out of order"
            unread.append((f"row {broken}", chain_problem))
        else:
            opening = opening if opening is not None else pairs[0][1] - pairs[0][0]
            closing = closing if closing is not None else pairs[-1][1]
    if opening is None or closing is None:
        if chain_problem:  # the file has balances and they disagree with its lines: say that, not that it has none
            raise StatementFileError(f"the running balances do not follow from the lines (row {broken}): {chain_problem}; or give the opening and the closing balance")
        raise StatementFileError("a CSV does not state its balances: give the opening and the closing balance, or use an export that has a running-balance column")
    lines = _dedupe([line for line, _, _ in kept])
    days = [ln.posted for ln in lines]
    start, end = options.start or (min(days) if days else date.min), options.end or (max(days) if days else date.min)
    return ParsedStatement(options.account, options.currency, start, end, opening, closing, lines, tuple(unread), tuple(notes))


# ---- by content --------------------------------------------------------------------------------------------------------------------------------------------------------------


def decode_text(raw: bytes) -> tuple[str, str]:
    """`(text, note)`: UTF-8 when it is, else Windows-1252 (what a bank's export on a desktop usually is) and the note says so."""
    try:
        return raw.decode("utf-8-sig"), ""
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252"), "the file is not UTF-8: read as Windows-1252"
        except UnicodeDecodeError:
            raise StatementFileError("the file is neither UTF-8 nor Windows-1252 text") from None


def parse_statement_file(name: str, raw: bytes, csv_options: CsvOptions | None = None) -> list[ParsedStatement]:
    """By the content, not the name: `<` starts a camt.053, `:20:` an MT940, anything else is a CSV, which needs `csv_options` (a CSV does not say its account, currency or format)."""
    if raw.lstrip()[:1] == b"<":
        return parse_camt053(raw)
    text, note = decode_text(raw)
    if re.search(r"^:20:", text, re.MULTILINE) or ("{4:" in text and ":20:" in text):
        parsed = parse_mt940(text)
    else:
        if csv_options is None:
            raise StatementFileError(f"{name} is neither a camt.053 nor an MT940 file, so it is read as a CSV, which needs its account, currency, date and number format")
        parsed = [parse_statement_csv(text, csv_options)]
    return [replace(p, notes=(note, *p.notes)) for p in parsed] if note else parsed
