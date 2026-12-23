"""Bank reconciliation, the pure half: the part of the close an agent must never do by itself.

A bank line is paired with an ERP invoice by rules a person can read (an invoice number in the memo, a vendor name from a table, an exact amount), and every
decision carries the sentence that justifies it. What the rules cannot settle is left `UNMATCHED` for a person; nothing here guesses, and nothing here writes.
The model's job (later) is to explain the exceptions this module returns and to draft the follow-up, never to produce or change a number.

Pure, so it lives in `app/core` beside the other pure halves (`system_runs.py`): standard library only, no store, no clock, no model. The finance module's tools and its
store (the invoices and bank lines these functions read) join it in `app/domains/finance/`. The rows it reads are cleaned first by `clean_bank_rows`, which says what it left out and why, so a
report can quote "3 of 52 rows excluded" instead of dropping them silently.
"""
import difflib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from itertools import combinations

# Decimal places a currency's amounts carry (ISO 4217 minor units, from SIX's list of 2026-09-17, without the funds codes: BOV, CHE, CHW, MXV, USN, UYI, COU). A VND or JPY amount with a fraction is a
# bad row, not a rounding to do. A currency is here only if the ledger can hold it: `fin_*.amount` is NUMERIC(20, 2), so the 3-decimal ones (BHD, IQD, JOD, KWD, LYD, OMR, TND) and the 4-decimal
# ones (CLF, UYW) are left out rather than silently rounded; a row in any currency not listed is excluded and reported. A bank's HUF, RON, SEK or TRY must be here, or its whole statement is refused.
_TWO_DECIMALS = (
    "AED AFN ALL AMD AOA ARS AUD AWG AZN BAM BBD BDT BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CNY COP CRC CUP CVE CZK DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS"
    "GIP GMD GTQ GYD HKD HNL HTG HUF IDR ILS INR IRR JMD KES KGS KHR KPW KYD KZT LAK LBP LKR LRD LSL MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK"
    "NPR NZD PAB PEN PGK PHP PKR PLN QAR RON RSD RUB SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TOP TRY TTD TWD TZS UAH USD UYU UZS VED VES WST"
    "XAD XCD XCG YER ZAR ZMW ZWG"
).split()
_NO_DECIMALS = ("BIF CLP DJF GNF ISK JPY KMF KRW PYG RWF UGX VND VUV XAF XOF XPF").split()
CURRENCY_EXPONENT: Mapping[str, int] = {**dict.fromkeys(_TWO_DECIMALS, 2), **dict.fromkeys(_NO_DECIMALS, 0)}

# A payment of the same amount to the same vendor this soon after one settled an invoice, with no open invoice left to take it and no invoice number in its memo, is
# reported as a possible second payment of that invoice. Policy, not mathematics: a person looks at every one.
SECOND_PAYMENT_WINDOW_DAYS = 14
# A shortfall that equals one of these shares of the invoice is said to look like an early-payment discount. A hint for a person, never a settlement: the terms are not in the ledger.
DISCOUNT_HINT_PCTS = (1, 2, 3, 5)
# A payment with no invoice number is compared with the sums of two or three of the vendor's open invoices only when there are few enough that the answer is not a coincidence of a long list.
COMBINATION_POOL = 20

# A counterparty that is not in the alias table is taken for a vendor only when it is close to exactly one of them.
FUZZY_MIN_RATIO = 0.88
FUZZY_MIN_MARGIN = 0.05

# Words that distinguish a company's legal form or a branch, not the company: "Acme Corp", "ACME CORPORATION LTD" and "ACME CORP SG" are one name.
_NAME_NOISE = frozenset({"corp", "corporation", "ltd", "limited", "co", "inc", "pte", "llc", "sg", "vn", "us", "the"})


class RowError(ValueError):
    """One bank row cannot be read; the message is what the data-quality report says."""


class Direction(StrEnum):
    OUT = "out"  # a payment the company made
    IN = "in"  # money that came in: a vendor's refund, a customer's receipt. The amount stays positive; the direction says which way it moved.


class InvoiceKind(StrEnum):
    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"  # a vendor's credit (QuickBooks's VendorCredit): it reduces what is owed and is never itself paid, so no payment is matched to it


class Outcome(StrEnum):
    MATCHED = "matched"
    PARTIAL = "partial"
    DUPLICATE = "duplicate"
    UNMATCHED = "unmatched"


@dataclass(frozen=True)
class SourceFormat:
    """How one bank writes a date and a number. Written down per source, never guessed: `03/04/2026` is two different days."""

    date: str
    decimal: str
    thousands: str


SOURCE_FORMATS: Mapping[str, SourceFormat] = {
    "bank_a": SourceFormat(date="%Y-%m-%d", decimal=".", thousands=","),
    "bank_b": SourceFormat(date="%d/%m/%Y", decimal=",", thousands="."),
}


@dataclass(frozen=True)
class Invoice:
    id: str
    vendor: str
    number: str
    amount: Decimal
    currency: str
    kind: InvoiceKind = InvoiceKind.INVOICE
    issued: date | None = None  # the ERP's own dates (QuickBooks's TxnDate and DueDate); None where the source has none
    due: date | None = None


@dataclass(frozen=True)
class BankLine:
    id: str  # unique in the tenant: an importer qualifies the bank's own id with the account when two accounts number their lines alike
    posted: date
    amount: Decimal
    currency: str
    memo: str
    counterparty: str
    direction: Direction = Direction.OUT
    account: str = "main"
    counterparty_account: str = ""  # the account the money went to or came from, where the bank prints it (normalized); empty when it does not. `account` above is the firm's own.


@dataclass(frozen=True)
class Decision:
    line_id: str
    outcome: Outcome
    invoice_ids: tuple[str, ...]
    reason: str  # the evidence, in a sentence a controller can check against the two source rows
    needs_review: bool  # True for everything but a match whose vendor name was in the table
    residual: Decimal | None = None  # what is still owed on a part-payment, in the invoice's currency


@dataclass(frozen=True)
class CleanResult:
    source: str
    lines: tuple[BankLine, ...]
    rejected: tuple[tuple[str, str], ...]  # (row id, why)

    def summary(self) -> str:
        total = len(self.lines) + len(self.rejected)
        text = f"{self.source}: {len(self.rejected)} of {total} rows excluded"
        return text + (": " + "; ".join(f"{rid} ({why})" for rid, why in self.rejected) if self.rejected else "")


def parse_amount(raw: str, currency: str, fmt: SourceFormat, *, allow_zero: bool = False) -> Decimal:
    exponent = CURRENCY_EXPONENT.get(currency)
    if exponent is None:
        raise RowError(f"currency {currency!r} is not one this module knows")
    text = raw.strip().replace(fmt.thousands, "").replace(fmt.decimal, ".")
    if not text:
        raise RowError("amount is missing")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise RowError(f"amount {raw!r} is not a number") from None
    step = Decimal(1).scaleb(-exponent)
    if value != value.quantize(step):
        raise RowError(f"amount {raw!r} has more decimals than {currency} allows")
    if value < 0 or (value == 0 and not allow_zero):  # a balance may be zero; a payment is not
        raise RowError(f"amount {raw!r} is not above zero (the direction column says which way money moved, never the sign)")
    return value.quantize(step)


def parse_direction(raw: str) -> Direction:
    """A row without a direction is a payment out: the sign of an amount means debit on one bank and credit on another, so it is never read as one."""
    text = raw.strip().lower()
    if not text:
        return Direction.OUT
    try:
        return Direction(text)
    except ValueError:
        raise RowError(f"direction {raw!r} is not in or out") from None


def parse_date(raw: str, fmt: SourceFormat) -> date:
    try:
        return datetime.strptime(raw.strip(), fmt.date).date()  # a calendar day from a statement: no time zone in it
    except ValueError:
        raise RowError(f"date {raw!r} is not {fmt.date}") from None


def clean_bank_rows(source: str, rows: Iterable[Mapping[str, str]]) -> CleanResult:
    """Rows as a bank wrote them (`id`, `date`, `amount`, `currency`, `memo`, `counterparty`, and optionally `direction` and `account`) to `BankLine`s; a row that cannot be read is reported, not repaired."""
    fmt = SOURCE_FORMATS[source]
    lines: list[BankLine] = []
    rejected: list[tuple[str, str]] = []
    for row in rows:
        try:
            lines.append(
                BankLine(
                    id=row["id"],
                    posted=parse_date(row["date"], fmt),
                    amount=parse_amount(row["amount"], row["currency"], fmt),
                    currency=row["currency"],
                    memo=row["memo"].strip(),
                    counterparty=row["counterparty"].strip(),
                    direction=parse_direction(row.get("direction", "")),
                    account=row.get("account", "").strip() or "main",
                )
            )
        except RowError as err:
            rejected.append((row["id"], str(err)))
    return CleanResult(source, tuple(lines), tuple(rejected))


def normalize_name(name: str) -> str:
    tokens = re.sub(r"[^a-z0-9]+", " ", name.casefold()).split()
    return " ".join(t for t in tokens if t not in _NAME_NOISE)


class VendorDirectory:
    """The vendor mapping table a person can read and correct: vendor id -> every name the vendor appears under."""

    def __init__(self, names: Mapping[str, Sequence[str]]) -> None:
        self._by_name: dict[str, str] = {}
        for vendor, aliases in names.items():
            for alias in aliases:
                owner = self._by_name.setdefault(normalize_name(alias), vendor)
                if owner != vendor:
                    raise ValueError(f"the name {alias!r} is listed under both {owner} and {vendor}")

    def resolve(self, counterparty: str) -> tuple[str, str] | None:
        """(vendor id, "alias" | "fuzzy"), or None when the name is no vendor's or is as close to two vendors as to one."""
        key = normalize_name(counterparty)
        if key in self._by_name:
            return self._by_name[key], "alias"
        best: dict[str, float] = defaultdict(float)
        for known, vendor in self._by_name.items():
            best[vendor] = max(best[vendor], difflib.SequenceMatcher(None, key, known).ratio())
        ranked = sorted(best.items(), key=lambda item: item[1], reverse=True)
        if ranked and ranked[0][1] >= FUZZY_MIN_RATIO and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= FUZZY_MIN_MARGIN):
            return ranked[0][0], "fuzzy"
        return None

    def find_in_text(self, text: str) -> tuple[str, str] | None:
        """(vendor id, "in text") when exactly one vendor has a name that appears in `text` as whole words, else None. For a bank that gives no payee column and writes it into the
        description (`ACH CREDIT ACME CORP INV-2026-0114`): used only when the counterparty is blank, and never settles on its own, because the line is then marked for a person."""
        tokens = normalize_name(text).split()
        found = {
            vendor
            for known, vendor in self._by_name.items()
            if (alias := known.split()) and any(tokens[i : i + len(alias)] == alias for i in range(len(tokens) - len(alias) + 1))
        }
        return (next(iter(found)), "in text") if len(found) == 1 else None


def invoice_ref(number: str) -> tuple[int, ...]:
    """Every run of digits in an invoice number, in order, as integers: `INV-2026-0114` is (2026, 114), `INV-0114`, `0114` and `114` are all (114,). Empty when there is no usable
    number (no digit, or a last run of zero). The year in a number is part of it: reading only the first run made two invoices of one year the same invoice."""
    runs = tuple(int(r) for r in re.findall(r"\d+", number))
    return runs if runs and runs[-1] > 0 else ()


def invoice_key(number: str) -> int | None:
    """The serial of an invoice number: its last run of digits (`INV-2026-0114` is 114). The index a lookup starts from; `invoice_ref` decides whether two numbers are the same one."""
    ref = invoice_ref(number)
    return ref[-1] if ref else None


def ref_text(ref: tuple[int, ...]) -> str:
    return "-".join(str(n) for n in ref)


def _names(memo_ref: tuple[int, ...], number_ref: tuple[int, ...]) -> bool:
    """A memo names an invoice when it gives its whole number, or its number without the leading parts (a payer who writes `114` for `INV-2026-0114`). Never the other way round:
    a memo with more parts than the invoice has (`2026-11-03` against invoice 3) names a different thing."""
    return len(memo_ref) <= len(number_ref) and number_ref[len(number_ref) - len(memo_ref) :] == memo_ref


# `INV-2026-0114`, `invoice #42`, `#42`; a bare number is the whole memo. A chain of parts joined by `-` or `/` is one number.
_NUMBER = r"\d+(?:[-/]\d+)*"
_INVOICE_REF = re.compile(rf"\binv(?:oice)?s?[\s\-#.:_]*({_NUMBER})\b|#\s*({_NUMBER})\b", re.IGNORECASE)
_BARE_NUMBER = re.compile(rf"^\s*({_NUMBER})\s*$")
# `INV 114 AND 115`, `invoices 114, 115`, `INV 114 & INV 115`: more numbers after the first, joined by a comma, `&`, `+` or `and`.
_MORE_NUMBERS = re.compile(rf"\s*(?:,|&|\+|\band\b)\s*(?:inv(?:oice)?[\s\-#.:_]*|#\s*)?({_NUMBER})\b", re.IGNORECASE)


def memo_invoice_refs(memo: str) -> list[tuple[int, ...]]:
    """The invoice numbers a bank memo names, once each, in order. `INV 00` (a memo the bank cut short) names none."""
    bare = _BARE_NUMBER.match(memo)
    texts = [bare.group(1)] if bare else []
    if not bare:
        for m in _INVOICE_REF.finditer(memo):
            texts.append(m.group(1) or m.group(2))
            more = _MORE_NUMBERS.match(memo, m.end())
            while more:
                texts.append(more.group(1))
                more = _MORE_NUMBERS.match(memo, more.end())
    refs: list[tuple[int, ...]] = []
    for text in texts:
        ref = invoice_ref(text)
        if ref and ref not in refs:
            refs.append(ref)
    return refs


def memo_invoice_keys(memo: str) -> list[int]:
    """The serials a memo names, once each (`memo_invoice_refs` keeps the whole numbers)."""
    keys: list[int] = []
    for ref in memo_invoice_refs(memo):
        if ref[-1] not in keys:
            keys.append(ref[-1])
    return keys


def find_duplicate_invoices(invoices: Iterable[Invoice]) -> list[tuple[Invoice, ...]]:
    """Invoices of one vendor with the same number, currency and amount, written however: the same bill entered twice (once from the PDF, once from the statement). `INV-2026-0114`
    and `INV-2026-0115` are two bills; `INV-0114` and `114` are one."""
    groups: dict[tuple[str, tuple[int, ...], InvoiceKind, str, Decimal], list[Invoice]] = defaultdict(list)
    for inv in invoices:
        groups[(inv.vendor, invoice_ref(inv.number), inv.kind, inv.currency, inv.amount)].append(inv)  # a credit note for a bill's amount is not that bill entered twice
    return [tuple(g) for key, g in sorted(groups.items(), key=lambda kv: kv[1][0].id) if len(g) > 1 and key[1]]


@dataclass
class _Ledger:
    """What the pass has already applied, so a second payment to a settled invoice is seen as one."""

    paid: dict[str, Decimal] = field(default_factory=dict)
    settled_by: dict[str, str] = field(default_factory=dict)  # invoice id -> the line that settled it
    settled_on: dict[str, date] = field(default_factory=dict)  # invoice id -> the day that line posted
    credits: dict[tuple[str, str], list[Invoice]] = field(default_factory=dict)  # (vendor, currency) -> the vendor's credit notes

    def remaining(self, inv: Invoice) -> Decimal:
        return inv.amount - self.paid.get(inv.id, Decimal(0))

    def settle(self, inv: Invoice, line: BankLine) -> None:
        self.settled_by[inv.id] = line.id
        self.settled_on[inv.id] = line.posted
        self.paid[inv.id] = inv.amount


def reconcile(lines: Iterable[BankLine], invoices: Iterable[Invoice], vendors: VendorDirectory) -> list[Decision]:
    """One decision per line, in posting order. Never raises on a line it cannot place: that is an `UNMATCHED` with the reason."""
    everything = list(invoices)
    all_invoices = [inv for inv in everything if inv.kind is InvoiceKind.INVOICE]  # a credit note is never paid, so no payment is matched to one
    by_key = invoices_by_key(all_invoices)
    ledger = _Ledger()
    for note in everything:
        if note.kind is InvoiceKind.CREDIT_NOTE:
            ledger.credits.setdefault((note.vendor, note.currency), []).append(note)
    return [_decide(line, all_invoices, by_key, vendors, ledger) for line in sorted(lines, key=lambda ln: (ln.posted, ln.id))]


def invoice_states(decisions: Iterable[Decision], invoices: Iterable[Invoice]) -> dict[str, tuple[str, Decimal]]:
    """`invoice id -> (settled | partial | open, still owed)` after these decisions. A credit note is not here: it is not owed, and nothing is paid against it."""
    payable = [inv for inv in invoices if inv.kind is InvoiceKind.INVOICE]
    owed = {inv.id: inv.amount for inv in payable}
    state = {inv.id: "open" for inv in payable}
    for d in decisions:
        for invoice_id in d.invoice_ids:
            if d.outcome is Outcome.MATCHED:
                state[invoice_id], owed[invoice_id] = "settled", Decimal(0)
            elif d.outcome is Outcome.PARTIAL and d.residual is not None:
                state[invoice_id], owed[invoice_id] = "partial", d.residual
    return {inv_id: (state[inv_id], owed[inv_id]) for inv_id in state}


def _unmatched(line: BankLine, reason: str) -> Decision:
    return Decision(line.id, Outcome.UNMATCHED, (), reason, needs_review=True)


def _second_payment(line: BankLine, vendor: str, invoices: list[Invoice], ledger: _Ledger) -> Decision | None:
    """A payment with no invoice number and no open invoice of its amount, soon after the same vendor's invoice of that amount was settled: very likely that invoice paid again.
    The most recently settled one is named."""
    twins = [
        i
        for i in invoices
        if i.vendor == vendor
        and i.currency == line.currency
        and i.amount == line.amount
        and i.id in ledger.settled_by
        and 0 <= (line.posted - ledger.settled_on[i.id]).days <= SECOND_PAYMENT_WINDOW_DAYS
    ]
    if not twins:
        return None
    twin = max(twins, key=lambda i: (ledger.settled_on[i.id], i.id))
    days = (line.posted - ledger.settled_on[twin.id]).days
    return Decision(
        line.id, Outcome.DUPLICATE, (twin.id,),
        f"no invoice number in the memo and {vendor} has no open invoice of {line.amount} {line.currency}, but {twin.number} of that amount was settled by "
        f"{ledger.settled_by[twin.id]} {days} day(s) earlier: possibly a second payment of it",
        needs_review=True,
    )  # fmt: skip


def invoices_by_key(invoices: Iterable[Invoice]) -> dict[int, list[Invoice]]:
    """The payable invoices indexed by the serial of their number (a credit note is never paid, so it is not here): the lookup `locate_invoice` starts from."""
    by_key: dict[int, list[Invoice]] = defaultdict(list)
    for inv in invoices:
        key = invoice_key(inv.number)
        if key is not None and inv.kind is InvoiceKind.INVOICE:
            by_key[key].append(inv)
    return by_key


def locate_invoice(ref: tuple[int, ...], currency: str, vendor: str, by_key: dict[int, list[Invoice]]) -> tuple[Invoice | None, str]:
    """The invoice of `vendor` that a reference names, in `currency`, or None and the sentence that says why not. A bank memo and a payment file are read by the same rule."""
    same_number = [i for i in by_key.get(ref[-1], []) if i.currency == currency and _names(ref, invoice_ref(i.number))]
    found = [i for i in same_number if i.vendor == vendor]
    if not found:
        owners = sorted({i.vendor for i in same_number})
        detail = f"it belongs to {', '.join(owners)}" if owners else "there is no such invoice in this currency"
        return None, f"the payer is {vendor} and {detail}"
    exact = [i for i in found if invoice_ref(i.number) == ref]
    found = exact or found  # a memo that gives the whole number settles the question; a shortened one may fit several
    if len({invoice_ref(i.number) for i in found}) > 1:  # the same bill entered twice is one reference; two different numbers are a choice only a person makes
        return None, f"{ref_text(ref)} fits more than one of {vendor}'s invoices ({', '.join(sorted({i.number for i in found}))}): a person picks"
    return found[0], ""


def _decide_several(line: BankLine, refs: list[tuple[int, ...]], resolved: tuple[str, str] | None, by_key: dict[int, list[Invoice]], ledger: _Ledger) -> Decision:
    """One payment, a memo that names several invoices. It settles them all only when every one is the payer's own, none was paid before, and what is still open on them adds up to
    the payment exactly. Anything else is `UNMATCHED` with the difference: a payment is never split by a guess about which invoice a shortfall belongs to."""
    names = f"the memo names {len(refs)} invoices ({', '.join(ref_text(r) for r in refs)})"
    if resolved is None:
        return _unmatched(line, f"{names} but {line.counterparty!r} is not a known vendor")
    vendor = resolved[0]
    invoices: list[Invoice] = []
    for ref in refs:
        inv, why = locate_invoice(ref, line.currency, vendor, by_key)
        if inv is None:
            return _unmatched(line, f"{names}, but for invoice {ref_text(ref)} {why}")
        invoices.append(inv)
    invoices = list({i.id: i for i in invoices}.values())  # `INV-2026-0114 AND 114` names one invoice twice
    if len(invoices) == 1:
        return _settle(line, invoices[0], f"invoice number {ref_text(refs[0])} in the memo", ledger, vendor_in_table=resolved[1] == "alias")
    numbers = ", ".join(i.number for i in invoices)
    settled = [i for i in invoices if i.id in ledger.settled_by]
    if settled and len(settled) == len(invoices):
        first = ", ".join(sorted({ledger.settled_by[i.id] for i in invoices}))
        return Decision(
            line.id, Outcome.DUPLICATE, tuple(i.id for i in invoices),
            f"{numbers} were already settled by {first}; this is a second payment of {line.amount} {line.currency}",
            needs_review=True,
        )  # fmt: skip
    if settled:
        return _unmatched(line, f"{names}, but {', '.join(i.number for i in settled)} was already settled by {ledger.settled_by[settled[0].id]} and the rest is open: a person splits it")
    owed = sum((ledger.remaining(i) for i in invoices), Decimal(0))
    if owed != line.amount:
        gap = abs(owed - line.amount)
        way = "short" if line.amount < owed else "over"
        hint = _credit_hint(vendor, line.currency, gap, ledger) if line.amount < owed else ""
        return _unmatched(line, f"{names} whose open amounts add up to {owed} {line.currency}, but {line.amount} was paid, {gap} {way}{hint}: a person decides")
    early = [i for i in invoices if i.issued is not None and line.posted < i.issued]
    rule = f"invoice numbers {', '.join(ref_text(r) for r in refs)} in the memo"
    if early:
        rule += f" (paid {line.posted}, before {', '.join(i.number for i in early)} was issued)"
    for inv in invoices:
        ledger.settle(inv, line)
    return Decision(
        line.id, Outcome.MATCHED, tuple(i.id for i in invoices),
        f"{rule}; amount equals the {owed} {line.currency} open on {len(invoices)} invoices ({numbers})",
        needs_review=resolved[1] != "alias" or bool(early),
    )  # fmt: skip


def _combination_hint(line: BankLine, vendor: str, invoices: list[Invoice], ledger: _Ledger) -> str:
    """A payment with no invoice number that equals the open amounts of two or three of the vendor's invoices, when exactly one such set exists. A hint for the person who splits it:
    an amount that happens to add up is not a reason to settle anything."""
    pool = [i for i in invoices if i.vendor == vendor and i.currency == line.currency and i.id not in ledger.settled_by and ledger.remaining(i) < line.amount]
    if len(pool) > COMBINATION_POOL:
        return ""
    sets = [c for size in (2, 3) for c in combinations(pool, size) if sum((ledger.remaining(i) for i in c), Decimal(0)) == line.amount]
    if len(sets) != 1:
        return ""
    return f"; the amount equals what is open on {' and '.join(i.number for i in sets[0])} together: a person confirms and splits it"


def _decide(line: BankLine, invoices: list[Invoice], by_key: dict[int, list[Invoice]], vendors: VendorDirectory, ledger: _Ledger) -> Decision:
    if line.direction is Direction.IN:
        return _unmatched(line, f"{line.amount} {line.currency} came in from {line.counterparty!r}: money in never settles an invoice, so a refund or a receipt is placed by a person")
    resolved = vendors.resolve(line.counterparty)
    if resolved is None and not line.counterparty.strip():
        resolved = vendors.find_in_text(line.memo)  # no payee column: the description may name the vendor
    refs = memo_invoice_refs(line.memo)
    if len(refs) > 1:
        return _decide_several(line, refs, resolved, by_key, ledger)
    if refs:
        ref = refs[0]
        if resolved is None:
            return _unmatched(line, f"the memo names invoice {ref_text(ref)} but {line.counterparty!r} is not a known vendor")
        found, why = locate_invoice(ref, line.currency, resolved[0], by_key)
        if found is None:
            return _unmatched(line, f"the memo names invoice {ref_text(ref)} but {why}")
        inv, rule = found, f"invoice number {ref_text(ref)} in the memo"
    else:
        if resolved is None:
            return _unmatched(line, f"no invoice number in the memo and {line.counterparty!r} is not a known vendor")
        open_same_amount = [
            i
            for i in invoices
            if i.vendor == resolved[0] and i.currency == line.currency and i.id not in ledger.settled_by and ledger.remaining(i) == line.amount
        ]
        if not open_same_amount and (again := _second_payment(line, resolved[0], invoices, ledger)) is not None:
            return again
        if len(open_same_amount) != 1:
            why = "no open invoice of that amount" if not open_same_amount else f"{len(open_same_amount)} open invoices of that amount"
            hint = _combination_hint(line, resolved[0], invoices, ledger) if not open_same_amount else ""
            return _unmatched(line, f"no invoice number in the memo, and {resolved[0]} has {why}{hint}")
        inv, rule = open_same_amount[0], "vendor and exact amount (the memo names no invoice)"
    return _settle(line, inv, rule, ledger, vendor_in_table=resolved[1] == "alias")


def _credit_hint(vendor: str, currency: str, shortfall: Decimal, ledger: _Ledger) -> str:
    notes = [n for n in ledger.credits.get((vendor, currency), []) if n.amount == shortfall]
    if len(notes) == 1:
        return f"; the shortfall equals credit note {notes[0].number} ({notes[0].id}) from the same vendor: a person applies the credit"
    return ""


def _shortfall_hint(inv: Invoice, shortfall: Decimal, ledger: _Ledger) -> str:
    """What a part-payment's shortfall looks like, for the person who decides. Never settles anything: the ledger holds neither the vendor's terms nor which credit was agreed."""
    exponent = Decimal(1).scaleb(-CURRENCY_EXPONENT.get(inv.currency, 2))
    if credit := _credit_hint(inv.vendor, inv.currency, shortfall, ledger):
        return credit
    if ledger.paid.get(inv.id, Decimal(0)) == 0:
        for pct in DISCOUNT_HINT_PCTS:
            if (inv.amount * pct / 100).quantize(exponent, rounding=ROUND_HALF_UP) == shortfall:
                return f"; the shortfall is {pct}% of the invoice, the size of an early-payment discount: a person checks the vendor's terms"
    return ""


def _settle(line: BankLine, inv: Invoice, rule: str, ledger: _Ledger, *, vendor_in_table: bool) -> Decision:
    if inv.id in ledger.settled_by:
        return Decision(
            line.id, Outcome.DUPLICATE, (inv.id,),
            f"{inv.number} was already settled by {ledger.settled_by[inv.id]}; this is a second payment of {line.amount} {line.currency}",
            needs_review=True,
        )  # fmt: skip
    early = inv.issued is not None and line.posted < inv.issued  # paid before the invoice existed: a wrong match, a backdated invoice or a prepayment, not the rules' to settle quietly
    if early:
        rule += f" (paid {line.posted}, before the invoice was issued {inv.issued})"
    remaining = ledger.remaining(inv)
    if line.amount > remaining:
        return _unmatched(line, f"{rule}, but {line.amount} is more than the {remaining} still open on {inv.number}")
    shortfall = remaining - line.amount
    if shortfall == 0:
        earlier = inv.amount - remaining
        ledger.settle(inv, line)
        suffix = f" (completes it: {earlier} was paid before)" if earlier else ""
        return Decision(line.id, Outcome.MATCHED, (inv.id,), f"{rule}; amount equals the open {remaining} {inv.currency}{suffix}", needs_review=not vendor_in_table or early)
    # Any shortfall is a part-payment. A payment out is debited by exactly what was sent, so a short one is not a bank fee (a fee is its own line, or comes off what the vendor
    # receives): it is a discount, a credit applied, a short-pay or a mistake, and only a person knows which. Closing it as "fee netted" left the vendor chasing the difference.
    hint = _shortfall_hint(inv, shortfall, ledger)
    ledger.paid[inv.id] = ledger.paid.get(inv.id, Decimal(0)) + line.amount
    return Decision(
        line.id, Outcome.PARTIAL, (inv.id,),
        f"{rule}; {line.amount} of the open {remaining} {inv.currency}, {shortfall} still owed{hint}",
        needs_review=True, residual=shortfall,
    )  # fmt: skip


def same_bank_line(kept: BankLine, new: BankLine) -> bool:
    """A line that arrives again is the same line when nothing differs. The counterparty's account is the one thing a later file may add: an older import had none, and one without it
    says nothing against one with it. Two different accounts on the same line is a conflict."""
    if kept.counterparty_account and new.counterparty_account and kept.counterparty_account != new.counterparty_account:
        return False
    return replace(kept, counterparty_account="") == replace(new, counterparty_account="")
