"""The NACHA (US ACH) file for a payment run (docs/TOOL_PATTERNS.md 201). Standard library only.

A US bank takes a payment file as fixed-width text: 94-character records, a file header, one batch of credits to the vendors, a control record for the batch and one for the file, then `9` records
to fill the last block of ten. It is the US counterpart of the SEPA file `payment_run.render_pain001` writes, with the same rule behind it: the model names invoices, and the amounts, accounts and
the paying side come from the books and an operator's setting.

- **Credits only.** The file pays vendors and holds no entry that debits the client's own account: the bank's origination agreement offsets it, which is how a payables file normally goes. A bank that
  wants a balancing debit in the file needs one added, and this does not write one.
- **CCD**, a corporate credit, because a vendor is a company. Each entry has one addenda record carrying the invoice number and the run's reference (`INV-0110 ABC123ABC123-001`), which is the text a
  statement keeps; the entry's own 15-character identification is the reference without its hyphen (`ABC123ABC123001`), so `run_trace.py` finds a payment by either.
- **A vendor's account** is `ROUTING:ACCOUNT` (nine digits whose check digit holds, then up to 17 letters and digits), checking. Anything else cannot be written and the run leaves the line out.
- The payer is an operator's setting (`parse_ach_origin`): the bank's routing number, the company identification the bank gave the client, and the bank's name. Never the model's.

It is checked here against the format's own arithmetic (record widths, counts, the entry hash, the totals, the block padding) by a validator written separately in the tests. It has not been accepted by a bank:
a bank's portal may want its own company entry description, an effective date that is a banking day (a weekend is moved, a federal holiday is not) or a different file ID modifier. It pays nothing: a person
uploads it and the client's signatory approves it.
"""
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.domains.finance.rules.payment_run import RunLine
from app.domains.finance.rules.payment_screen import aba_routing_ok, us_account

RECORD = 94
BLOCK = 10  # records to a block: the file is padded with `9` records to a multiple of this
MAX_CENTS = 10**10 - 1  # the amount field is ten digits of cents
MAX_AMOUNT = Decimal(MAX_CENTS) / 100
_REFERENCE = re.compile(r"[0-9a-f]{12}-\d{3}")


@dataclass(frozen=True)
class AchOrigin:
    routing: str  # the bank's routing number (the client's ODFI), check digit holding
    company_id: str  # what the bank gave the client to originate under: ten letters or digits
    bank_name: str


def parse_ach_origin(raw: str) -> AchOrigin | None:
    """`021000021:1234567890:JPMORGAN CHASE` (the bank's routing number, the company identification, the bank's name); empty means no ACH file. Raises `ValueError` that names the setting and what is wrong with
    it and never repeats the value."""
    if not raw.strip():
        return None
    routing, _, rest = raw.partition(":")
    company_id, _, bank = rest.partition(":")
    routing, company_id, bank = routing.strip(), company_id.strip().upper(), bank.strip()
    if not aba_routing_ok(routing):
        raise ValueError("FINANCE_ACH_ORIGIN: the first part is not a nine-digit routing number whose check digit holds")
    if not re.fullmatch(r"[0-9A-Z]{10}", company_id):
        raise ValueError("FINANCE_ACH_ORIGIN: the second part is not a company identification of ten letters or digits")
    if not bank or len(_ascii(bank, 23).strip()) == 0:
        raise ValueError("FINANCE_ACH_ORIGIN: the third part is not the bank's name")
    return AchOrigin(routing, company_id, bank)


def _ascii(value: str, width: int) -> str:
    """A text field: accents folded to plain letters, nothing outside printable ASCII, capitals, one space between words, cut to `width` and padded with spaces to it."""
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7e]", " ", text)).strip().upper()
    return text[:width].ljust(width)


def _num(value: int, width: int) -> str:
    """A number field, zero-filled; a value that does not fit is an error and never a silently shortened total."""
    if value < 0 or len(str(value)) > width:
        raise ValueError(f"{value} does not fit in {width} digits")
    return str(value).zfill(width)


def _cents(amount: Decimal) -> int:
    cents = amount * 100
    if cents != cents.to_integral_value() or not 0 < cents <= MAX_CENTS:
        raise ValueError(f"{amount} is not a positive dollar amount of at most {MAX_AMOUNT}")
    return int(cents)


def render_nacha(lines: Sequence[RunLine], *, origin: AchOrigin, company_name: str, created: datetime, effective_on: date) -> str:
    """The file, `\\n` between records. Every line must be US dollars to a `ROUTING:ACCOUNT` that `us_account` reads and carry a run reference; the caller left the others out already, so reaching here with
    one is a bug and raises `ValueError`."""
    if not lines:
        raise ValueError("a payment file with no payment is not written")
    odfi = origin.routing[:8]
    entries: list[str] = []
    total_cents = 0
    entry_hash = 0
    for seq, ln in enumerate(lines, start=1):
        parsed = us_account(ln.account)
        if ln.currency != "USD" or parsed is None or not _REFERENCE.fullmatch(ln.end_to_end_id):
            raise ValueError("a NACHA line is US dollars to a routing and account number, with the run's reference")
        routing, number = parsed
        cents = _cents(ln.amount)
        total_cents += cents
        entry_hash += int(routing[:8])
        trace = f"{odfi}{_num(seq, 7)}"
        text = _ascii(f"{ln.invoice_number} {ln.end_to_end_id}", 80)
        entries += [
            f"622{routing[:8]}{routing[8]}{number.ljust(17)}{_num(cents, 10)}{ln.end_to_end_id.replace('-', '').upper()}{_ascii(ln.payee, 22)}  1{trace}",
            f"705{text}{_num(1, 4)}{_num(seq, 7)}",
        ]
    hashed = _num(entry_hash % 10**10, 10)
    credits = _num(total_cents, 12)
    count = len(entries)
    run = lines[0].end_to_end_id.split("-")[0].upper()
    records = [
        f"101 {origin.routing}{origin.company_id}{created:%y%m%d}{created:%H%M}A094101{_ascii(origin.bank_name, 23)}{_ascii(company_name, 23)}{_ascii(run[:8], 8)}",
        f"5220{_ascii(company_name, 16)}{' ' * 20}{origin.company_id}CCD{_ascii('PAYABLES', 10)}{' ' * 6}{effective_on:%y%m%d}{' ' * 3}1{odfi}{_num(1, 7)}",
        *entries,
        f"8220{_num(count, 6)}{hashed}{_num(0, 12)}{credits}{origin.company_id}{' ' * 19}{' ' * 6}{odfi}{_num(1, 7)}",
    ]
    blocks = -(-(len(records) + 1) // BLOCK)
    records.append(f"9{_num(1, 6)}{_num(blocks, 6)}{_num(count, 8)}{hashed}{_num(0, 12)}{credits}{' ' * 39}")
    records += ["9" * RECORD] * (blocks * BLOCK - len(records))
    return "\n".join(records) + "\n"
