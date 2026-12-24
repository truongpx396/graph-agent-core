"""The statement traced back to the payment runs (docs/TOOL_PATTERNS.md 199): the use case over the ledger and the run store, published through `usecases.py`.

What decides is `rules/run_trace.py`. This reads the period's bank lines (and the ones before it, because a run executed on the last day of the month can show up in the next), every run that could fall in
them, and the vendors, and hands them to the rule. It writes nothing.
"""
from dataclasses import dataclass
from datetime import date, timedelta

from app.domains.finance.ports import ledger_store, payment_run_store
from app.domains.finance.rules.reconciliation import BankLine, VendorDirectory
from app.domains.finance.rules.run_trace import RunPayment, Trace, trace

LOOKBACK = timedelta(days=14)  # a run asked for the bank to execute up to this long before the period's first day can still show in it


@dataclass(frozen=True)
class Traced:
    trace: Trace
    first: date
    last: date
    money_out: int  # the period's money-out lines the rule looked at


async def trace_period(tenant: str, first: date, last: date) -> Traced:
    store = ledger_store.get()
    span = await store.bank_line_span(tenant)
    lines: list[BankLine] = [ln for ln in await store.bank_lines(tenant, last) if ln.posted >= first]
    runs = await payment_run_store.get().runs_between(tenant, first - LOOKBACK, last)
    payments = [RunPayment(r.id, r.execute_on, ln) for r in runs for ln in r.lines]
    vendors = VendorDirectory(await store.vendor_names(tenant))
    result = trace(lines, payments, vendors, as_of=span[1] if span else last)
    return Traced(result, first, last, sum(1 for ln in lines if ln.direction.value == "out"))
