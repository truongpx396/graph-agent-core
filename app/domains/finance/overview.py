"""What the team looks at to know the payment control is working: the open holds and where each waits, the last payment run and what it left out, and the bank's money-out lines of the
month so far traced back to the runs (docs/TOOL_PATTERNS.md 202). `usecases.overview` reads the stores and calls these; `GET /v1/finance/overview` serves it.

Everything here is a pure shaping of what the control recorded and of what the same rules the agent's tools use decided (`hold_stage`, `run_trace.trace`, `reconcile`): no model wrote a figure and
nothing is written. A part with nothing behind it (no run prepared, no bank line loaded) is None, so the page says so instead of showing a zero that reads as "all clear".
"""
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from app.domains.finance.ports import StoredRun
from app.domains.finance.rules.hold_evidence import EvidenceRecord, hold_stage
from app.domains.finance.rules.payment_run import LeftOut
from app.domains.finance.rules.reconciliation import Outcome

if TYPE_CHECKING:  # the use case that calls these lives in usecases.py, which imports this module: the types are only named
    from app.domains.finance.run_trace import Traced
    from app.domains.finance.usecases import PeriodResult, ResolvedPeriod

SHOWN = 10  # lines listed per kind: the count is always the whole, the list is what fits on a page


@dataclass(frozen=True)
class OpenHold:
    hold_id: int
    invoice_id: str
    invoice_number: str
    vendor: str
    amount: Decimal
    currency: str
    reason: str
    proposed_by: str
    since: datetime | None
    age_days: int | None
    stage: str
    next_step: str


@dataclass(frozen=True)
class RunSummary:
    id: str
    prepared_by: str
    prepared_at: datetime
    execute_on: date
    payments: int
    totals: dict[str, Decimal]  # per currency: amounts in two currencies are never added together
    left_out: tuple[LeftOut, ...]


@dataclass(frozen=True)
class BankLineRow:
    kind: str  # outside, redirected, twice, different, unseen, unplaced, paid_twice
    posted: date | None
    who: str
    amount: Decimal
    currency: str
    note: str


@dataclass(frozen=True)
class BankCheck:
    first: date
    last: date
    how: str
    money_out: int
    traced: int
    account_unchecked: int
    other_out: int
    counts: dict[str, int]  # outside, redirected, twice, different, unseen, unplaced, paid_twice: the whole, whatever `lines` shows
    lines: tuple[BankLineRow, ...]


@dataclass(frozen=True)
class Overview:
    generated_at: datetime
    holds: tuple[OpenHold, ...]
    last_run: RunSummary | None
    bank_check: BankCheck | None


def _age(since: datetime | None, now: datetime) -> int | None:
    return max((now - since).days, 0) if since is not None else None


def hold_rows(records: Sequence[EvidenceRecord], now: datetime) -> tuple[OpenHold, ...]:
    rows = []
    for record in records:
        f = record.facts
        stage, step = hold_stage(f)
        rows.append(OpenHold(f.hold_id, f.invoice_id, f.invoice_number, f.vendor, f.amount, f.currency, f.reason, f.proposed_by, f.proposed_at, _age(f.proposed_at, now), stage, step))
    return tuple(rows)


def run_summary(run: StoredRun | None) -> RunSummary | None:
    if run is None:
        return None
    totals: dict[str, Decimal] = {}
    for line in run.lines:
        totals[line.currency] = totals.get(line.currency, Decimal(0)) + line.amount
    return RunSummary(run.id, run.prepared_by, run.prepared_at, run.execute_on, len(run.lines), dict(sorted(totals.items())), run.left_out)


def bank_check(period: "ResolvedPeriod", traced: "Traced", placed: "PeriodResult") -> BankCheck:
    result = traced.trace
    on = placed.lines
    lines = {
        "outside": [BankLineRow("outside", ln.posted, ln.counterparty, ln.amount, ln.currency, "no approved run asked for this payment") for ln in result.outside],
        "redirected": [BankLineRow("redirected", t.bank.posted, t.bank.counterparty, t.bank.amount, t.bank.currency, f"the bank paid another account than run {t.payment.run_id} asked for") for t in result.redirected],
        "twice": [BankLineRow("twice", t.bank.posted, t.bank.counterparty, t.bank.amount, t.bank.currency, f"run {t.payment.run_id}'s payment appears a second time") for t in result.twice],
        "different": [BankLineRow("different", t.bank.posted, t.bank.counterparty, t.bank.amount, t.bank.currency, f"run {t.payment.run_id} asked for {t.payment.line.amount} {t.payment.line.currency}") for t in result.different],
        "unseen": [BankLineRow("unseen", p.execute_on, p.line.payee, p.line.amount, p.line.currency, f"run {p.run_id} asked for it and the bank shows nothing") for p in result.unseen],
        "unplaced": [BankLineRow("unplaced", on[d.line_id].posted, on[d.line_id].counterparty, on[d.line_id].amount, on[d.line_id].currency, d.reason) for d in placed.in_period(Outcome.UNMATCHED)],
        "paid_twice": [BankLineRow("paid_twice", on[d.line_id].posted, on[d.line_id].counterparty, on[d.line_id].amount, on[d.line_id].currency, d.reason) for d in placed.in_period(Outcome.DUPLICATE)],
    }
    return BankCheck(
        first=period.start,
        last=period.end,
        how=period.how,
        money_out=traced.money_out,
        traced=len(result.traced),
        account_unchecked=result.account_unchecked,
        other_out=result.other_out,
        counts={kind: len(rows) for kind, rows in lines.items()},
        lines=tuple(row for rows in lines.values() for row in rows[:SHOWN]),
    )
