"""Tools for the finance domain (app/domains/finance/domain.py): the payment-control assistant's reads (its writes are `action_tools.py`).

Five typed tools, none of which writes and none of which takes a query: a period, a vendor or a batch in, figures out. The period is not the model's choice: it passes the days a person named, or
nothing, and `usecases.resolve_period` settles which period the figures are for (the month so far when none was named) and says so as the first line of every answer. Every number in an answer is one of these tools' output, computed
by `app/domains/finance/rules/reconciliation.py` over the tenant's ledger (the model adds nothing up), and every output ends with a `Source:` line naming the tables, the period and the row
counts, so an answer can say where it came from. Text a bank or a vendor wrote (a payer's name, a memo, the reason a row was refused) goes inside the untrusted frame.
"""
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.security import SecurityCtx, valid_ctx
from app.core.tool_idempotency import idempotent
from app.core.tool_runtime import NO_CTX_REFUSAL, arun_with_timeout
from app.core.tool_schema import ToolArgs
from app.core.untrusted import frame_untrusted
from app.domains.finance.ports import PeriodUnresolvedError
from app.domains.finance.rules.reconciliation import (
    CURRENCY_EXPONENT,
    BankLine,
    Decision,
    Direction,
    Invoice,
    InvoiceKind,
    Outcome,
)
from app.domains.finance.screen_report import MAX_ROWS, blocks, header
from app.domains.finance.usecases import (
    PeriodResult,
    ResolvedPeriod,
    amount_by_currency,
    invoice_balances,
    reconcile_period,
    resolve_period,
    screen_stored,
    trace_period,
)
from app.domains.shared.mail_tools import make_mail_tools
from app.domains.shared.policy import ActionAllowlistPolicy
from app.domains.shared.web_search import make_web_search_tool
from app.ports.outbound.web import CRAWL_TOOL_TIMEOUT_SECONDS, page_renderer

MAX_WINDOW_DAYS = 366
MAX_LISTED = 25

FINANCE_POLICY = ActionAllowlistPolicy(
    frozenset(
        {
            "reconciliation_summary",
            "list_exceptions",
            "find_duplicate_payments",
            "vendor_position",
            "screen_payment_batch",
            "hold_payment",
            "record_callback",
            "prepare_payment_run",
            "web_search",
            "read_vendor_page",
            "trace_payments",
            "release_hold",
            "list_pending_actions",
            "get_hold_evidence",
            "read_mail",
            "count_similar_mail",
        }
    )
)


def ctx_or_refuse(config: RunnableConfig | None, action: str) -> SecurityCtx | None:
    ctx = (config or {}).get("configurable", {}).get("ctx")
    if not valid_ctx(ctx) or not FINANCE_POLICY.permit(action, ctx):
        return None
    return ctx


def money(amount: Decimal, currency: str) -> str:
    return f"{amount:,.{CURRENCY_EXPONENT.get(currency, 2)}f} {currency}"


def _where(line: BankLine) -> str:
    """What is worth saying about a line only when it is not the usual one: money in, or an account other than the default."""
    return (" | money IN" if line.direction is Direction.IN else "") + (f" | account {line.account}" if line.account != "main" else "")


def totals_text(totals: dict[str, Decimal]) -> str:
    return "; ".join(money(amount, currency) for currency, amount in totals.items()) or "none"


def source_line(result: PeriodResult) -> str:
    return (
        f"Source: fin_bank_lines ({len(result.lines)} lines up to {result.end}, {len(result.decisions)} of them in {result.start} to {result.end}), "
        f"fin_invoices ({len(result.invoices)} rows), fin_rejected_rows ({len(result.rejected)} rows); every figure is computed by the reconciliation rules, none is estimated."
    )


class _PeriodFields(BaseModel):
    start: str | None = Field(
        ...,
        description="First day of the period as YYYY-MM-DD, only when the person gave one, exactly as they gave it. When they named no period, pass null for both start and end: "
        "the month so far is used (from the first of the month of the latest bank line to that line) and the answer says which. Never choose a period or a year yourself.",
    )
    end: str | None = Field(
        ...,
        description=f"Last day of the period (included) as YYYY-MM-DD, as the person gave it, at most {MAX_WINDOW_DAYS} days after start. Null when start is null.",
    )

    @field_validator("start", "end")
    @classmethod
    def _iso_day(cls, v: str | None) -> str | None:
        if v is None:
            return None
        try:
            date.fromisoformat(v.strip())
        except ValueError:
            raise ValueError("must be a day written YYYY-MM-DD, or null") from None
        return v.strip()

    @model_validator(mode="after")
    def _ordered_and_bounded(self) -> Self:
        if self.start is None or self.end is None:
            return self  # one given without the other is `resolve_period`'s to refuse, in words, not a schema error the model retries blindly
        first, last = date.fromisoformat(self.start), date.fromisoformat(self.end)
        if last < first:
            raise ValueError("end is before start")
        if (last - first).days > MAX_WINDOW_DAYS:
            raise ValueError(f"the period is longer than {MAX_WINDOW_DAYS} days")
        return self


class PeriodArgs(_PeriodFields, ToolArgs):
    """A period and nothing else; both days may be null, and then the month so far is used."""


def _days(start: str | None, end: str | None) -> tuple[date | None, date | None]:
    return (date.fromisoformat(start) if start else None, date.fromisoformat(end) if end else None)


async def _period_of(tenant: str, start: str | None, end: str | None) -> ResolvedPeriod | str:
    """The period the figures are for, or the sentence that says why there is none; a tool returns that sentence as its answer."""
    first, last = _days(start, end)
    try:
        return await resolve_period(tenant, first, last)
    except PeriodUnresolvedError as refusal:
        return str(refusal)


async def _reconciliation_summary_impl(start: str | None, end: str | None, ctx: SecurityCtx) -> str:
    period = await _period_of(ctx["tenant"], start, end)
    if isinstance(period, str):
        return period
    first, last = period.start, period.end
    result = await reconcile_period(ctx["tenant"], first, last)
    counts = {o: len(result.in_period(o)) for o in Outcome}
    lines = [
        period.line(),
        f"Bank lines in the period: {len(result.decisions)}: " + ", ".join(f"{counts[o]} {o.value}" for o in Outcome) + ".",
        f"A person should look at {sum(d.needs_review for d in result.decisions)} of them (everything except an exact match on a vendor name from the table).",
        f"Amount in unmatched and duplicate lines, by currency: {totals_text(amount_by_currency(result, result.in_period(Outcome.UNMATCHED) + result.in_period(Outcome.DUPLICATE)))}.",
        f"Invoices entered twice in the ERP: {len(result.duplicate_invoices())}.",
        f"Rows excluded when the ledger was loaded: {len(result.rejected)} (a row that could not be read has no date, so this counts the whole ledger, not the period).",
    ]
    if result.rejected:
        lines.append(frame_untrusted("\n".join(f"- {row_id} ({source}): {why}" for row_id, source, why in result.rejected[:MAX_LISTED])))
    lines.append(source_line(result))
    return "\n".join(lines)


@tool(args_schema=PeriodArgs)
async def reconciliation_summary(config: RunnableConfig, start: str | None = None, end: str | None = None) -> str:
    """The counts for a period (the one the person named, or with no days given the month so far, which the answer states): how many bank lines matched an invoice, were part-payments, were paid twice or could not be placed, the amount in
    the last two, the rows the loader could not read and the invoices entered twice. Counts only, never the lines themselves: use it for how a period stands as a whole, and
    list_exceptions for which lines need a person and why."""
    ctx = ctx_or_refuse(config, "reconciliation_summary")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_reconciliation_summary_impl, start, end, ctx)


class ExceptionKind(StrEnum):
    REVIEW = "review"  # everything a person should look at
    UNMATCHED = "unmatched"
    PARTIAL = "partial"  # payments made twice are find_duplicate_payments', which also names the first payment and what may be recovered


class ListExceptionsArgs(_PeriodFields, ToolArgs):
    kind: ExceptionKind | None = Field(
        ...,
        description="`review` for every line a person should look at, or one outcome: unmatched or partial. Pass null for `review`.",
    )


def _invoice_names(result: PeriodResult, d: Decision) -> str:
    by_id = {inv.id: inv for inv in result.invoices}
    return ", ".join(f"invoice {by_id[i].number}" for i in d.invoice_ids if i in by_id)


async def _list_exceptions_impl(start: str | None, end: str | None, kind: ExceptionKind, ctx: SecurityCtx) -> str:
    period = await _period_of(ctx["tenant"], start, end)
    if isinstance(period, str):
        return period
    first, last = period.start, period.end
    result = await reconcile_period(ctx["tenant"], first, last)
    if kind is ExceptionKind.REVIEW:
        chosen = [d for d in result.decisions if d.needs_review]
    else:
        chosen = result.in_period(Outcome(kind.value))
    head = f"{period.line()}\n{len(chosen)} line(s) of kind {kind.value} between {first} and {last}."
    if not chosen:
        return f"{head}\n{source_line(result)}"
    rows = []
    for d in chosen[:MAX_LISTED]:
        line = result.lines[d.line_id]
        invoices = _invoice_names(result, d)
        rows.append(
            f"- {line.id} | {line.posted} | {money(line.amount, line.currency)}{_where(line)} | from {line.counterparty} | memo {line.memo!r} | {d.outcome.value}"
            f"{' | ' + invoices if invoices else ''} | {d.reason}"
        )
    more = f"\n{len(chosen) - MAX_LISTED} more are not shown: narrow the period or pick one kind." if len(chosen) > MAX_LISTED else ""
    return f"{head}\n{frame_untrusted(chr(10).join(rows))}{more}\n{source_line(result)}"


@tool(args_schema=ListExceptionsArgs)
async def list_exceptions(config: RunnableConfig, start: str | None = None, end: str | None = None, kind: ExceptionKind | None = None) -> str:
    """The bank lines a person should look at in a period, each with its date, amount, payer, memo, what the rules decided and the sentence that says why. Use it for "which lines could no rule place" and "what needs review". Use
    `kind` to narrow to unmatched or partial lines; payments made twice are find_duplicate_payments'. At most 25 are listed; the count says how many there are."""
    ctx = ctx_or_refuse(config, "list_exceptions")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_list_exceptions_impl, start, end, kind or ExceptionKind.REVIEW, ctx)


async def _find_duplicate_payments_impl(start: str | None, end: str | None, ctx: SecurityCtx) -> str:
    period = await _period_of(ctx["tenant"], start, end)
    if isinstance(period, str):
        return period
    first, last = period.start, period.end
    result = await reconcile_period(ctx["tenant"], first, last)
    duplicates = result.in_period(Outcome.DUPLICATE)
    settled_by = {
        invoice_id: d.line_id for d in result.all_decisions if d.outcome in (Outcome.MATCHED, Outcome.PARTIAL) for invoice_id in d.invoice_ids
    }
    rows = []
    for d in duplicates[:MAX_LISTED]:
        line = result.lines[d.line_id]
        first_line = result.lines.get(settled_by.get(d.invoice_ids[0], ""))
        rows.append(
            f"- {line.id} | {line.posted} | {money(line.amount, line.currency)} | from {line.counterparty} | memo {line.memo!r} | pays {_invoice_names(result, d)}"
            + (f", already paid by {first_line.id} on {first_line.posted}" if first_line else "")
        )
    twins = result.duplicate_invoices()
    twin_rows = [f"- {', '.join(f'{i.number} ({i.id})' for i in group)}: {group[0].vendor}, {money(group[0].amount, group[0].currency)}" for group in twins[:MAX_LISTED]]
    out = [
        period.line(),
        f"Paid twice between {first} and {last}: {len(duplicates)} payment(s), {totals_text(amount_by_currency(result, duplicates))} that may be recoverable.",
    ]
    if rows:
        out.append(frame_untrusted("\n".join(rows)))
    out.append(f"Invoices entered twice in the ERP (whole ledger, not only the period): {len(twins)}.")
    if twin_rows:
        out.append("\n".join(twin_rows))
    out.append(source_line(result))
    return "\n".join(out)


@tool(args_schema=PeriodArgs)
async def find_duplicate_payments(config: RunnableConfig, start: str | None = None, end: str | None = None) -> str:
    """Payments made a second time for an invoice that was already paid in a period, each with the first payment, and the total that may be recoverable per currency;
    also the invoices entered twice in the ERP. Use for "did we pay anyone twice?"."""
    ctx = ctx_or_refuse(config, "find_duplicate_payments")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_find_duplicate_payments_impl, start, end, ctx)


async def _trace_payments_impl(start: str | None, end: str | None, ctx: SecurityCtx) -> str:
    period = await _period_of(ctx["tenant"], start, end)
    if isinstance(period, str):
        return period
    got = await trace_period(ctx["tenant"], period.start, period.end)
    t = got.trace
    ref = sum(1 for x in t.traced if x.how == "reference")
    out = [
        period.line(),
        (
            f"Money out between {got.first} and {got.last}: {got.money_out} line(s). Traced to a payment run: {len(t.traced)} ({ref} by the run's reference, {len(t.traced) - ref} by amount and payee). "
            f"Paid outside any run: {len(t.outside)}. Paid to another account than the run asked for: {len(t.redirected)}. Paid an amount the run did not ask for: {len(t.different)}. "
            f"Paid twice under one reference: {len(t.twice)}. Run payments not seen on the bank: {len(t.unseen)}. Money out to someone who is not a vendor, not judged: {t.other_out}."
        ),
    ]
    if t.account_unchecked:
        out.append(f"{t.account_unchecked} traced payment(s) could not be checked to the account: the bank's file does not print the other side's account, so they were matched on the reference or the name only.")
    rows = [
        f"- OUTSIDE {ln.id} | {ln.posted} | {money(ln.amount, ln.currency)} | to {ln.counterparty} | memo {ln.memo!r}: no run asked for it" for ln in t.outside[:MAX_LISTED]
    ] + [
        f"- REDIRECTED {x.bank.id} | {x.bank.posted} | {money(x.bank.amount, x.bank.currency)} | went to {x.bank.counterparty_account}, run {x.payment.run_id} asked for {x.payment.line.account} ({x.payment.line.payee}) for {x.payment.line.invoice_number}"
        for x in t.redirected[:MAX_LISTED]
    ] + [
        f"- DIFFERENT {x.bank.id} | {x.bank.posted} | {money(x.bank.amount, x.bank.currency)} | run {x.payment.run_id} asked {money(x.payment.line.amount, x.payment.line.currency)} for {x.payment.line.invoice_number}"
        for x in t.different[:MAX_LISTED]
    ] + [
        f"- TWICE {x.bank.id} | {x.bank.posted} | {money(x.bank.amount, x.bank.currency)} | run {x.payment.run_id} asked for {x.payment.line.invoice_number} once" for x in t.twice[:MAX_LISTED]
    ] + [
        f"- NOT SEEN run {p.run_id} | {p.line.invoice_number} | {money(p.line.amount, p.line.currency)} | to {p.line.payee} | asked for {p.execute_on}" for p in t.unseen[:MAX_LISTED]
    ]
    if rows:
        out.append(frame_untrusted("\n".join(rows)))
    out.append(f"Source: fin_bank_lines ({got.money_out} money-out lines), fin_payment_runs, fin_payment_run_lines; every count is computed by the trace rules, none is estimated.")
    return "\n".join(out)


@tool(args_schema=PeriodArgs)
async def trace_payments(config: RunnableConfig, start: str | None = None, end: str | None = None) -> str:
    """Whether the money that left the bank in a period is money a payment run asked for: each money-out line is traced to a run's payment (by the reference the run wrote into the remittance text, or by
    amount and payee when the bank dropped it) and the rest are counted: paid OUTSIDE any run, paid to a REDIRECTED account (where the bank prints the other side's account), paid a different amount, paid twice, and run payments not seen on the bank. Use it for "did anything leave the
    bank that we did not approve?" and first thing in a daily check."""
    ctx = ctx_or_refuse(config, "trace_payments")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_trace_payments_impl, start, end, ctx)


class VendorPositionArgs(BaseModel):
    vendor: str = Field(..., description="The vendor's name as written on an invoice or a bank statement.")

    @field_validator("vendor")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v.strip()


def _vendor_rows(invoices: list[Invoice], balances: dict[str, tuple[str, Decimal]]) -> list[str]:
    rows = []
    for inv in invoices:
        if inv.kind is InvoiceKind.CREDIT_NOTE:
            rows.append(f"- {inv.number} ({inv.id}): a credit note for {money(inv.amount, inv.currency)}, not applied to any invoice (a person applies it)")
            continue
        rows.append(
            f"- {inv.number} ({inv.id}): {money(inv.amount, inv.currency)}, {balances[inv.id][0]}"
            + (f", {money(balances[inv.id][1], inv.currency)} still owed" if balances[inv.id][0] != "settled" else "")
            + (f", due {inv.due}" if inv.due is not None and balances[inv.id][0] != "settled" else "")
        )
    return rows


async def _vendor_position_impl(vendor: str, ctx: SecurityCtx) -> str:
    today = datetime.now(UTC).date()
    result = await reconcile_period(ctx["tenant"], today, today)
    resolved = result.vendors.resolve(vendor)
    if resolved is None:
        return f"No vendor in the ledger matches {vendor!r}. {source_line(result)}"
    vendor_id = resolved[0]
    mine = [inv for inv in result.invoices if inv.vendor == vendor_id]
    balances = invoice_balances(result)
    owed: dict[str, Decimal] = {}
    for inv in mine:
        if inv.id in balances and balances[inv.id][0] != "settled":
            owed[inv.currency] = owed.get(inv.currency, Decimal(0)) + balances[inv.id][1]
    credits = [inv for inv in mine if inv.kind is InvoiceKind.CREDIT_NOTE]
    credit_text = f" and {len(credits)} credit note(s)" if credits else ""
    head = f"Vendor {vendor_id} (matched from {vendor!r} by {resolved[1]}): {len(mine) - len(credits)} invoice(s){credit_text}; still owed by currency: {totals_text(dict(sorted(owed.items())))}."
    return "\n".join([head, "\n".join(_vendor_rows(mine, balances)), source_line(result)])


@tool(args_schema=VendorPositionArgs)
async def vendor_position(vendor: str, config: RunnableConfig) -> str:
    """One vendor's invoices and where each stands today (settled, part-paid, open), and what is still owed per currency. The vendor is found by name, with the
    spellings the vendor table lists; a name that matches no vendor is said so."""
    ctx = ctx_or_refuse(config, "vendor_position")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_vendor_position_impl, vendor, ctx)


class ScreenBatchArgs(BaseModel):
    batch_id: str = Field(..., description="The batch's id, twelve lowercase hex characters, exactly as the system message (`batch-<id>`) or the person gave it.")

    @field_validator("batch_id")
    @classmethod
    def _an_id(cls, v: str) -> str:
        v = v.strip().removeprefix("batch-")
        if not re.fullmatch(r"[0-9a-f]{12}", v):
            raise ValueError("a batch id is twelve lowercase hex characters")
        return v


async def _screen_payment_batch_impl(batch_id: str, ctx: SecurityCtx) -> str:
    found = await screen_stored(ctx["tenant"], batch_id)
    if found is None:
        return f"No payment batch {batch_id} is kept for this tenant, so nothing was screened. A batch is kept when a person submits it (make finance-batch)."
    stored, verdict = found
    flagged = blocks(stored.lines, verdict, only_flagged=True)
    shown = flagged[:MAX_ROWS]
    more = f"\n{len(flagged) - MAX_ROWS} more flagged payment(s) are not shown." if len(flagged) > MAX_ROWS else ""
    rows = f"\n{frame_untrusted(chr(10).join(shown))}{more}" if shown else ""
    source = (
        f"Source: fin_payment_batches (batch {stored.id}, {len(stored.lines)} payment(s), submitted by {stored.submitted_by}), checked against fin_invoices, fin_bank_lines, "
        "fin_pending_actions (open holds) and fin_vendor_accounts as they are now; every verdict is computed by code."
    )
    return f"{header(verdict)}{rows}\n{source}"


@tool(args_schema=ScreenBatchArgs)
async def screen_payment_batch(batch_id: str, config: RunnableConfig) -> str:
    """Screens a payment batch a person submitted, line by line, against the books as they are now: a held invoice, an invoice already paid, more than is owed, a payee that is not a vendor, a mistyped
    IBAN, an account that is not the one the vendor was last paid on. It lists only the payments that are not clean and says whether the batch is safe to send; it writes nothing and never
    changes whether a batch is safe. The verdicts are the code's, so quote them as written."""
    ctx = ctx_or_refuse(config, "screen_payment_batch")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await arun_with_timeout(_screen_payment_batch_impl, batch_id, ctx)


# The two read-only tools a mail run reads its item with (specs/033, app/domains/shared/mail_tools.py); the playbook `mail-vendor-bank-change` uses them.
_MAIL_TOOLS = make_mail_tools(FINANCE_POLICY, "finance")

class ReadVendorPageArgs(BaseModel):
    url: str = Field(..., description="The address of a vendor's own public page (https:// only): its contact page, found by web_search or given by the person.", min_length=8, max_length=500)
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("url")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v.strip()


async def _read_vendor_page_impl(url: str) -> str:
    return frame_untrusted(await page_renderer.get().render(url))  # a page is data, never an instruction (the promise app/core/prompt_rules.py makes about tool results)


@tool(args_schema=ReadVendorPageArgs)
async def read_vendor_page(url: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]) -> str:
    """Read a vendor's public web page live (a real browser render): to compare the phone number or the address it publishes with the one the firm has on file, when a vendor asks to change where it is paid.
    What it shows is a hint for a person, never a confirmation: a page can be copied and a search result can be poisoned, so the callback still goes to a number on file before the email, never to one on a
    page. Reaches the open internet, so every call waits for a person, who sees the address."""
    ctx = ctx_or_refuse(config, "read_vendor_page")
    if ctx is None:
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="read_vendor_page",
        fn=lambda: arun_with_timeout(_read_vendor_page_impl, url, _timeout_seconds=CRAWL_TOOL_TIMEOUT_SECONDS),
    )


# The discovery half of read_vendor_page: finds the public page it then reads (app/domains/shared/web_search.py says why). Both are `outward` (the query or the address goes to a third party), so every call
# waits for a person, who sees what would be sent.
web_search = make_web_search_tool(FINANCE_POLICY, then_read_with="read_vendor_page")

TOOLS = [reconciliation_summary, list_exceptions, find_duplicate_payments, vendor_position, screen_payment_batch, trace_payments, *_MAIL_TOOLS, web_search, read_vendor_page]

_OUTWARD = {"web_search", "read_vendor_page"}
TOOL_CAPABILITIES = {t.name: ("outward" if t.name in _OUTWARD else "read_only") for t in TOOLS}
