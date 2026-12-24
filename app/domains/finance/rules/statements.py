"""The pure half of a statement import: standard library and `reconciliation.py` only, so the same decision runs in the store, a job and a test.

A statement is a bank's own claim: this account, this currency, these days, opened at X and closed at Y. The lines imported with it must explain the difference exactly, or a line is
missing, doubled or wrong, and a month reconciled on top of it is reconciled on sand. `statement_refusal` says why a file does not add up, in a sentence a person can act on.

Nothing here signs a month off: that is the ERP's closing date (QuickBooks's and Xero's own lock), and a second one beside it was a second place for the same fact.
"""
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise

from app.domains.finance.rules.reconciliation import BankLine, Direction


@dataclass(frozen=True)
class Statement:
    account: str
    currency: str
    start: date  # the first day it covers
    end: date  # the last day it covers
    opening: Decimal  # the balance the bank says the account opened with (negative: overdrawn)
    closing: Decimal


def period_of(day: date) -> str:
    """The calendar month a day belongs to, as `YYYY-MM`."""
    return f"{day.year:04d}-{day.month:02d}"


def movement(lines: Sequence[BankLine]) -> Decimal:
    """What the lines did to the balance: money in adds, money out takes away."""
    return sum((ln.amount if ln.direction is Direction.IN else -ln.amount for ln in lines), Decimal(0))


def statement_refusal(statement: Statement, lines: Sequence[BankLine], unreadable: int = 0) -> str | None:
    """None when the statement adds up; else why it does not. Nothing here is repaired: a file that does not foot is sent back, not corrected."""
    if statement.end < statement.start:
        return f"the statement ends ({statement.end}) before it starts ({statement.start})"
    if unreadable:
        return f"{unreadable} row(s) could not be read, so the statement cannot be checked against its balances: fix them and import it again"
    for ln in lines:
        if ln.account != statement.account:
            return f"line {ln.id} is on account {ln.account!r}, not the statement's {statement.account!r}"
        if ln.currency != statement.currency:
            return f"line {ln.id} is in {ln.currency}, not the statement's {statement.currency}"
        if not statement.start <= ln.posted <= statement.end:
            return f"line {ln.id} is dated {ln.posted}, outside the statement's {statement.start} to {statement.end}"
    moved = movement(lines)
    explained = statement.opening + moved
    if explained != statement.closing:
        gap = statement.closing - explained
        return (
            f"opening {statement.opening} plus the lines' movement {moved} is {explained}, but the statement closes at {statement.closing}: "
            f"{abs(gap)} {'more' if gap > 0 else 'less'} than the lines explain, so a line is missing or wrong"
        )
    return None


def chain_gaps(statements: Sequence[Statement]) -> list[str]:
    """Where one account's statements do not join: a statement must open with the balance the one before it closed with. A gap means a whole statement is missing (or one was restated),
    which no single statement's own check can see. Said, not refused: a first statement has nothing before it, and a person decides what a gap is."""
    gaps: list[str] = []
    ordered = sorted(statements, key=lambda s: (s.account, s.currency, s.end))
    for before, after in pairwise(ordered):
        if (before.account, before.currency) == (after.account, after.currency) and after.opening != before.closing:
            gaps.append(
                f"account {after.account!r} ({after.currency}): the statement ending {before.end} closes at {before.closing} but the next one, ending {after.end}, opens at "
                f"{after.opening}: a statement between them is missing, or one was restated"
            )
    return gaps


def month_bounds(month: str) -> tuple[date, date]:
    """The first and last day of a `YYYY-MM` month."""
    year, number = int(month[:4]), int(month[5:7])
    following = date(year + 1, 1, 1) if number == 12 else date(year, number + 1, 1)
    return date(year, number, 1), following - timedelta(days=1)

