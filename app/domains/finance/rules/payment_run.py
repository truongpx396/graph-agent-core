"""The payment run: which invoices go into a bank file, and the file itself (docs/TOOL_PATTERNS.md 198). Standard library only.

The payment's remittance text is the invoice number and the run's own reference for the line (`<run>-<nnn>`): a statement keeps the remittance text, so the reference is what lets the bank's line be traced
back to the run (`run_trace.py`, pattern 199). The vendor sees it beside its own invoice number.

A payment run is the moment a hold either stops money or does not: a file that lists every open invoice pays a held one. This builds the file from the invoices a person named, each at what is still
owed to the vendor's account on file, runs every line through the same screen a batch from anywhere else passes (`payment_screen.screen_batch`), and writes ONLY the lines that came out clean. A line that
did not is left out with the sentence that says why, and nothing in the file is a guess: an account is the one the books hold, an amount is what the ledger says is owed, and a currency with no paying
account set up is left out and said.

The file is ISO 20022 `pain.001.001.03`, a credit transfer initiation: what a SEPA bank takes, and what the batch reader (`payment_files.py`) already reads, so a file written here reads back as the same lines.
When an operator has set a US ACH origin (`FINANCE_ACH_ORIGIN`) a run of US dollar payments is a NACHA file instead (`nacha.py`, pattern 201). It pays nothing: a person uploads it and the client's signatory approves
it in the bank.
"""
import hashlib
import re
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from app.domains.finance.rules.payment_screen import (
    BatchLine,
    BatchVerdict,
    KnownAccount,
    LineVerdict,
    Status,
    iban_checksum_fails,
    normalize_account,
    us_account,
)
from app.domains.finance.rules.reconciliation import (
    CURRENCY_EXPONENT,
    Invoice,
    InvoiceKind,
)

NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
MAX_LINES = 200  # a run for a person to look at; a larger one is a different job
_TEXT_MAX = 70  # what pain.001.001.03 allows in a name or a remittance line
ACH_MAX = Decimal("99999999.99")  # what the ten-digit amount field of a NACHA entry holds
FileFormat = Literal["pain.001", "nacha"]


@dataclass(frozen=True)
class PayerAccount:
    iban: str  # normalized
    bic: str | None


def parse_payer_accounts(raw: str) -> dict[str, PayerAccount]:
    """`EUR=DE89370400440532013000:COBADEFFXXX,USD=GB82WEST12345698765432` as `currency -> account` (the BIC after a colon is optional). The paying accounts are an operator's setting, never the model's: a
    run that named its own would be a way to move money out of any account. Raises `ValueError`, naming the entry and never the account, for one that is not an IBAN with correct check digits."""
    accounts: dict[str, PayerAccount] = {}
    for entry in (part.strip() for part in raw.split(",") if part.strip()):
        currency, _, rest = entry.partition("=")
        iban, _, bic = rest.partition(":")
        currency, number = currency.strip().upper(), normalize_account(iban)
        label = f"the entry for {currency}" if re.fullmatch(r"[A-Z]{3}", currency) and "=" in entry else "an entry"  # never the text itself: with no equals sign it IS the account
        if currency not in CURRENCY_EXPONENT or not number or iban_checksum_fails(number) or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", number):
            raise ValueError(f"FINANCE_PAYER_ACCOUNTS: {label} is not a currency, an equals sign and an IBAN with correct check digits")
        if bic.strip() and not re.fullmatch(r"[A-Za-z]{6}[A-Za-z0-9]{2}([A-Za-z0-9]{3})?", bic.strip()):
            raise ValueError(f"FINANCE_PAYER_ACCOUNTS: the BIC in {label} is not a BIC")
        accounts[currency] = PayerAccount(number, bic.strip().upper() or None)
    return accounts


@dataclass(frozen=True)
class RunLine:
    n: int  # 1-based in the file
    invoice_id: str
    invoice_number: str
    vendor: str
    payee: str
    account: str  # normalized: the vendor's account on file
    amount: Decimal
    currency: str
    end_to_end_id: str


@dataclass(frozen=True)
class LeftOut:
    invoice_id: str
    invoice_number: str
    vendor: str
    amount: Decimal
    currency: str
    why: str


def candidates(
    invoices: Sequence[Invoice],
    owed: Mapping[str, tuple[str, Decimal]],
    *,
    ids: Sequence[str],
    due_by: date | None,
    in_flight: Mapping[str, str],
) -> tuple[list[Invoice], list[LeftOut]]:
    """The invoices a run is asked to pay, and those it refuses before any screen. Asked for by id, or every open bill due on or before `due_by`; a credit note is never paid, a settled invoice has nothing
    owed, and one already in a run still waiting for the bank (`in_flight`: invoice id -> the run) is not paid again, which is how a second run on Tuesday does not pay Monday's invoices twice."""
    by_id = {i.id: i for i in invoices}
    chosen: list[Invoice] = []
    left: list[LeftOut] = []
    wanted = [by_id[i] for i in ids if i in by_id] if ids else sorted((i for i in invoices if i.due is not None and due_by is not None and i.due <= due_by), key=lambda i: (i.due, i.id))
    for missing in (i for i in ids if i not in by_id):
        left.append(LeftOut(missing, missing, "", Decimal(0), "", "there is no such invoice in this tenant's ledger"))
    for inv in dict.fromkeys(wanted):
        state, still = owed.get(inv.id, ("open", inv.amount))
        if inv.kind is InvoiceKind.CREDIT_NOTE:
            if ids:
                left.append(LeftOut(inv.id, inv.number, inv.vendor, inv.amount, inv.currency, "a credit note is applied by a person, never paid"))
        elif state == "settled":
            if ids:
                left.append(LeftOut(inv.id, inv.number, inv.vendor, inv.amount, inv.currency, "already settled in the ledger: nothing is owed"))
        elif inv.id in in_flight:
            left.append(LeftOut(inv.id, inv.number, inv.vendor, still, inv.currency, f"already in payment run {in_flight[inv.id]}, which is still waiting for the bank: not paid again"))
        else:
            chosen.append(inv)
    return chosen, left


def current_account(known: Sequence[KnownAccount]) -> KnownAccount | None:
    """The account a vendor is paid on now: the one most recently paid or confirmed (the same choice the screen compares a batch with), or None when the books hold none."""
    if not known:
        return None
    return max(known, key=lambda k: max(d for d in (k.last_paid, k.verified_on, date.min) if d is not None))


def choose_format(chosen: Sequence[Invoice], owed: Mapping[str, tuple[str, Decimal]], *, ach: bool) -> tuple[FileFormat, list[Invoice], list[LeftOut]]:
    """The file's format, and the invoices that fit it. With an ACH origin set, a run that has any US dollar payment is a NACHA file, which holds US dollars only: the others are left out with the reason and are
    prepared in a run of their own. Without one, or with no US dollar payment, it is `pain.001` and nothing is left out."""
    if not ach or not any(inv.currency == "USD" for inv in chosen):
        return "pain.001", list(chosen), []
    kept = [inv for inv in chosen if inv.currency == "USD"]
    left = [
        LeftOut(inv.id, inv.number, inv.vendor, owed.get(inv.id, ("open", inv.amount))[1], inv.currency, f"this run is a NACHA file, which holds US dollars only: prepare the {inv.currency} payments in their own run")
        for inv in chosen
        if inv.currency != "USD"
    ]
    return "nacha", kept, left


def next_banking_day(day: date) -> date:
    """`day`, or the Monday after a weekend. A federal holiday is not known here: the bank moves such a day itself."""
    return day + timedelta(days=(7 - day.weekday()) % 7 if day.weekday() >= 5 else 0)


def lines_to_screen(
    chosen: Sequence[Invoice],
    owed: Mapping[str, tuple[str, Decimal]],
    accounts: Mapping[str, Sequence[KnownAccount]],
    payees: Mapping[str, str],
    payable: Collection[str],
    *,
    ach: bool = False,
) -> tuple[list[BatchLine], dict[int, Invoice], list[LeftOut]]:
    """One payment per invoice, at what is still owed, to the vendor's account on file, ready for the screen; with the invoice each line is for, by the line's position (two vendors may use one
    invoice number). An invoice that cannot even become a line (no account on file, no paying account for its currency, and for a NACHA file an account that is not `ROUTING:ACCOUNT` with a routing number
    whose check digit holds, or an amount the file cannot carry) is left out here with the reason. `payable` is the currencies a paying account is set up for."""
    lines: list[BatchLine] = []
    for_line: dict[int, Invoice] = {}
    left: list[LeftOut] = []
    for inv in chosen:
        _, still = owed.get(inv.id, ("open", inv.amount))
        account = current_account(accounts.get(inv.vendor, ()))
        if account is None:
            left.append(LeftOut(inv.id, inv.number, inv.vendor, still, inv.currency, f"no account of {inv.vendor} is on file: a person confirms one with the vendor by phone first"))
        elif inv.currency not in payable:
            left.append(LeftOut(inv.id, inv.number, inv.vendor, still, inv.currency, f"no paying account is set up for {inv.currency} (FINANCE_PAYER_ACCOUNTS)"))
        elif ach and inv.currency == "USD" and us_account(account.account) is None:
            left.append(LeftOut(inv.id, inv.number, inv.vendor, still, inv.currency, f"the account of {inv.vendor} on file is not a US routing number and account (ROUTING:ACCOUNT, with a routing number whose check digit holds), so a NACHA file cannot pay it"))
        elif ach and inv.currency == "USD" and still > ACH_MAX:
            left.append(LeftOut(inv.id, inv.number, inv.vendor, still, inv.currency, f"{still} is more than one NACHA entry holds ({ACH_MAX})"))
        else:
            lines.append(BatchLine(len(lines) + 1, payees.get(inv.vendor, inv.vendor), account.account, still, inv.currency, inv.number, inv.number, inv.id))
            for_line[len(lines)] = inv
    return lines, for_line, left


def split(for_line: Mapping[int, Invoice], lines: Sequence[BatchLine], verdict: BatchVerdict, execute_on: date) -> tuple[list[RunLine], list[LeftOut]]:
    """The clean lines, numbered for the file, and the others left out with the screen's own sentences. Only a clean line is written: a line for a person to look at is not a payment to send, and when the
    screen left any row unread nothing is written at all."""
    clean: list[RunLine] = []
    left: list[LeftOut] = []
    verdicts: dict[int, LineVerdict] = {v.n: v for v in verdict.lines}
    for line in lines:
        inv = for_line[line.n]
        v = verdicts[line.n]
        if v.status is Status.CLEAN and not verdict.unread:
            n = len(clean) + 1
            clean.append(RunLine(n, inv.id, inv.number, inv.vendor, line.payee, line.account, line.amount, line.currency, ""))
        else:
            why = "; ".join(text for _, text in v.findings) or "the screen could not judge it"
            left.append(LeftOut(inv.id, inv.number, inv.vendor, line.amount, line.currency, why))
    run = run_id(clean, execute_on)
    return [RunLine(c.n, c.invoice_id, c.invoice_number, c.vendor, c.payee, c.account, c.amount, c.currency, f"{run}-{c.n:03d}") for c in clean], left


def run_id(lines: Sequence[RunLine], execute_on: date) -> str:
    """Twelve hex characters naming exactly these payments (invoice, account, amount, currency) for one execution day: the same set on the same day is the same run, so two calls at once make one; the same
    invoices for another day are another instruction to the bank, and another run."""
    material = f"{execute_on.isoformat()}\n" + "\n".join(f"{ln.invoice_id}|{ln.account}|{ln.amount}|{ln.currency}" for ln in sorted(lines, key=lambda ln: (ln.invoice_id, ln.account)))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def totals(lines: Sequence[RunLine]) -> dict[str, Decimal]:
    """What the file pays per currency, added up here and never by the model; two currencies are never added together."""
    out: dict[str, Decimal] = defaultdict(Decimal)
    for ln in lines:
        out[ln.currency] += ln.amount
    return dict(sorted(out.items()))


_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")  # a character XML 1.0 forbids: one in a payee's name would make the whole file unreadable


def _text(value: str) -> str:
    """A name or a remittance line for the file: forbidden characters dropped, whitespace made single, cut to what the schema allows, then escaped. Written here and not taken from the standard library's `xml`
    package, which this file never parses with and whose import a scanner (rightly) takes as a reason to look."""
    cleaned = re.sub(r"\s+", " ", _NOT_XML.sub("", value)).strip()[:_TEXT_MAX]
    return cleaned.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _amount(value: Decimal, currency: str) -> str:
    return f"{value:.{CURRENCY_EXPONENT.get(currency, 2)}f}"


def render_pain001(lines: Sequence[RunLine], *, payer_name: str, payers: Mapping[str, PayerAccount], created: datetime, execute_on: date) -> str:
    """The credit transfer file, one payment-information block per currency (each debits the paying account set up for that currency). Every text is escaped and cut to what the schema allows; an amount is
    written in the currency's own number of decimals. Raises `ValueError` for a line whose currency has no paying account: the caller left those out already, so reaching here is a bug, not a case."""
    if not lines:
        raise ValueError("a payment file with no payment is not written")
    run = run_id(lines, execute_on)
    total = totals(lines)
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<Document xmlns="{NAMESPACE}">',
        "<CstmrCdtTrfInitn>",
        (
            f"<GrpHdr><MsgId>RUN-{run}</MsgId><CreDtTm>{created.strftime('%Y-%m-%dT%H:%M:%S')}</CreDtTm><NbOfTxs>{len(lines)}</NbOfTxs>"
            f"<CtrlSum>{sum(total.values(), Decimal(0)):.2f}</CtrlSum><InitgPty><Nm>{_text(payer_name)}</Nm></InitgPty></GrpHdr>"
        ),
    ]
    for currency in sorted({ln.currency for ln in lines}):
        payer = payers.get(currency)
        if payer is None:
            raise ValueError(f"no paying account for {currency}")
        block = [ln for ln in lines if ln.currency == currency]
        out += [
            "<PmtInf>",
            f"<PmtInfId>RUN-{run}-{currency}</PmtInfId><PmtMtd>TRF</PmtMtd><BtchBookg>true</BtchBookg><NbOfTxs>{len(block)}</NbOfTxs><CtrlSum>{total[currency]:.{CURRENCY_EXPONENT.get(currency, 2)}f}</CtrlSum>",
            *(["<PmtTpInf><SvcLvl><Cd>SEPA</Cd></SvcLvl></PmtTpInf>"] if currency == "EUR" else []),
            f"<ReqdExctnDt>{execute_on.isoformat()}</ReqdExctnDt>",
            f"<Dbtr><Nm>{_text(payer_name)}</Nm></Dbtr><DbtrAcct><Id><IBAN>{payer.iban}</IBAN></Id></DbtrAcct>",
            f"<DbtrAgt><FinInstnId>{f'<BIC>{payer.bic}</BIC>' if payer.bic else '<Othr><Id>NOTPROVIDED</Id></Othr>'}</FinInstnId></DbtrAgt>",
            "<ChrgBr>SLEV</ChrgBr>",
        ]
        for ln in block:
            out.append(
                f"<CdtTrfTxInf><PmtId><EndToEndId>{ln.end_to_end_id}</EndToEndId></PmtId>"
                f'<Amt><InstdAmt Ccy="{currency}">{_amount(ln.amount, currency)}</InstdAmt></Amt>'
                f"<Cdtr><Nm>{_text(ln.payee)}</Nm></Cdtr><CdtrAcct><Id><IBAN>{ln.account}</IBAN></Id></CdtrAcct>"
                f"<RmtInf><Ustrd>{_text(f'{ln.invoice_number} {ln.end_to_end_id}')}</Ustrd></RmtInf></CdtTrfTxInf>"
            )
        out.append("</PmtInf>")
    out += ["</CstmrCdtTrfInitn>", "</Document>"]
    return "\n".join(out) + "\n"
