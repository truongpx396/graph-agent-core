"""Tracing the bank's money-out lines back to the payment runs a person approved (docs/TOOL_PATTERNS.md 199). Standard library only.

A control is only a control if what left the bank can be shown to have come through it. Each payment a run wrote carries a reference (`RunLine.end_to_end_id`, also written into the payment's remittance
text, which is what a statement keeps). This reads a period's money-out lines and says, for each, whether a run asked for it:

- **traced**: the line carries a run's reference and the amount and currency are the run's (or, for a bank that drops the reference, the amount, currency and vendor match one run payment that is due);
- **different**: it carries a run's reference but another amount or currency: the bank paid something the run did not ask for;
- **redirected**: it is a run's payment (by reference, or by amount and vendor) but the bank says the money went to another account than the run asked for. Only where the bank prints the other
  side's account (an MT940 `?31`, a camt `CdtrAcct`, a CSV column): the payee's name is the one thing a redirected payment keeps, so a name match alone is not proof it arrived where it was sent;
- **twice**: a run's reference again, after one line already used it;
- **outside**: money out to a vendor that no run asked for. That is the line this exists to find;
- **unseen**: a run payment whose day has passed by more than the grace with nothing on the bank: not paid, refused by the signatory, or paid under another name.

Money out to someone who is not a vendor (payroll, tax, the bank's own fee) is counted and not judged: nothing here knows what it should have been. A traced line whose bank prints no account
is counted (`account_unchecked`), so "traced" is never read as "checked to the account" when it was not. No store, no clock and no model.
"""
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.domains.finance.rules.payment_run import RunLine
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Direction,
    VendorDirectory,
)

REFERENCE = re.compile(r"\b([0-9a-f]{12})-?(\d{3})\b", re.IGNORECASE)  # the SEPA text keeps the hyphen; a NACHA entry's own 15-character identification (and a bank's capitals) does not
UNSEEN_GRACE = timedelta(days=3)  # a payment executes the day asked and shows on a statement within a day or two
FALLBACK_WINDOW = (timedelta(days=1), timedelta(days=7))  # a payment with no reference is matched only if it posted from a day before to a week after the run's day


@dataclass(frozen=True)
class RunPayment:
    """One payment of one run, with the day the run asked the bank to execute it."""

    run_id: str
    execute_on: date
    line: RunLine


@dataclass(frozen=True)
class Traced:
    bank: BankLine
    payment: RunPayment
    how: str  # `reference` or `amount and payee`


@dataclass(frozen=True)
class Trace:
    traced: list[Traced] = field(default_factory=list)
    different: list[Traced] = field(default_factory=list)
    twice: list[Traced] = field(default_factory=list)
    outside: list[BankLine] = field(default_factory=list)
    unseen: list[RunPayment] = field(default_factory=list)
    other_out: int = 0  # money out to someone who is not a vendor: counted, not judged
    redirected: list[Traced] = field(default_factory=list)
    account_unchecked: int = 0  # traced lines whose bank printed no account for the other side: matched on the reference or the name, not on where the money went

    @property
    def problems(self) -> int:
        return len(self.different) + len(self.twice) + len(self.outside) + len(self.redirected)


def _elsewhere(line: BankLine, payment: RunPayment) -> bool:
    """True when the bank printed the other side's account and it is not the one the run asked for. A bank that prints none, or a run line with none, says nothing either way."""
    return bool(line.counterparty_account and payment.line.account and line.counterparty_account != payment.line.account)


def _checked(line: BankLine, payment: RunPayment) -> bool:
    return bool(line.counterparty_account and payment.line.account)


def trace(lines: Sequence[BankLine], payments: Sequence[RunPayment], vendors: VendorDirectory, as_of: date) -> Trace:
    """`lines` are the period's bank lines (money in is ignored), `payments` every payment of every run that could fall in it, `as_of` the latest day the bank has told us about (not the wall clock: a
    statement that stops on the 10th says nothing about the 12th)."""
    by_ref = {p.line.end_to_end_id: p for p in payments}
    used: set[str] = set()
    result = Trace()
    other_out = 0
    unchecked = 0
    for line in sorted((ln for ln in lines if ln.direction is Direction.OUT), key=lambda ln: (ln.posted, ln.id)):
        ref = next((r for r in (f"{head}-{tail}".lower() for head, tail in REFERENCE.findall(line.memo)) if r in by_ref), None)
        if ref is not None:
            payment = by_ref[ref]
            hit = Traced(line, payment, "reference")
            if ref in used:
                result.twice.append(hit)
            elif _elsewhere(line, payment):  # before the amount: the account is the more serious difference, and a line is one verdict
                used.add(ref)
                result.redirected.append(hit)
            elif (line.amount, line.currency) != (payment.line.amount, payment.line.currency):
                used.add(ref)
                result.different.append(hit)
            else:
                used.add(ref)
                result.traced.append(hit)
                unchecked += not _checked(line, payment)
            continue
        resolved = vendors.resolve(line.counterparty)
        vendor = resolved[0] if resolved else None
        if vendor is None:
            other_out += 1
            continue
        due_all = [
            p
            for p in sorted(payments, key=lambda p: (p.execute_on, p.line.n))
            if p.line.end_to_end_id not in used
            and p.line.vendor == vendor
            and (p.line.amount, p.line.currency) == (line.amount, line.currency)
            and p.execute_on - FALLBACK_WINDOW[0] <= line.posted <= p.execute_on + FALLBACK_WINDOW[1]
        ]
        due = next((p for p in due_all if not _elsewhere(line, p)), None)  # a payment to the account the bank shows, if there is one, before one it was redirected from
        if due is None and due_all:
            used.add(due_all[0].line.end_to_end_id)
            result.redirected.append(Traced(line, due_all[0], "amount and payee"))
        elif due is None:
            result.outside.append(line)
        else:
            used.add(due.line.end_to_end_id)
            result.traced.append(Traced(line, due, "amount and payee"))
            unchecked += not _checked(line, due)
    unseen = [p for p in sorted(payments, key=lambda p: (p.execute_on, p.run_id, p.line.n)) if p.line.end_to_end_id not in used and p.execute_on + UNSEEN_GRACE < as_of]
    return Trace(result.traced, result.different, result.twice, result.outside, unseen, other_out, result.redirected, unchecked)
