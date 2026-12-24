"""The finance records the team reads, both staff only and for the caller's own tenant, both reads that change nothing and say nothing a model wrote:

- `GET /v1/finance/holds/{invoice_id}/evidence`: the evidence record of the holds on one invoice, as a printable page, a CSV or plain text (docs/TOOL_PATTERNS.md 196). The team's record of who
  phoned which number and who lifted a hold, not a customer's; the page carries no script and no outside file.
- `GET /v1/finance/overview`: the open holds and where each waits, the last payment run and what it left out, and the month so far's bank lines traced back to the runs: what the web client's
  "Payment controls" page shows (docs/TOOL_PATTERNS.md 202).
"""
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field

from app.adapters.inbound.api.deps import get_staff_ctx
from app.core.config import settings
from app.core.domain_access import is_enabled
from app.core.security import SecurityCtx
from app.domains.finance import usecases

router = APIRouter(tags=["finance"])

MEDIA = {"html": "text/html; charset=utf-8", "csv": "text/csv; charset=utf-8", "text": "text/plain; charset=utf-8"}
# The page shows text other people wrote (an email's sender, a note): nothing in it may run or load, whatever got through the escaping.
HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.get(
    "/v1/finance/holds/{invoice_id}/evidence",
    response_class=Response,
    responses={
        200: {"description": "The record, in the form asked for.", "content": {"text/html": {}, "text/csv": {}, "text/plain": {}}},
        403: {"description": "The caller is not staff."},
        404: {"description": "No hold was ever recorded on this invoice, or the finance domain is not enabled."},
    },
)
async def hold_evidence(
    invoice_id: Annotated[str, Path(min_length=1, max_length=64, description="The ERP invoice id, as `list_pending_actions` prints it.")],
    form: Annotated[Literal["html", "csv", "text"], Query(alias="format", description="`html` is a page to print or save as a PDF; `csv` one row per event; `text` the lines the agent shows.")] = "html",
    ctx: SecurityCtx = Depends(get_staff_ctx),
) -> Response:
    """Every hold ever recorded on the invoice, open or released, with the email it names, the numbers the firm already had, any phone or email replaced around the email, each call, and
    who lifted the hold and why, ending in whether that meets the callback rule. Only the caller's own tenant is read."""
    if not is_enabled("finance", settings):
        raise HTTPException(404, "The finance domain is not enabled on this deployment.")
    body = await usecases.hold_evidence(ctx["tenant"], invoice_id, form, datetime.now(UTC))
    if body is None:
        raise HTTPException(404, f"No hold was ever recorded on invoice {invoice_id}.")
    headers = dict(HEADERS)
    if form == "csv":
        headers["Content-Disposition"] = f'attachment; filename="hold-evidence-{re.sub(r"[^A-Za-z0-9._-]", "_", invoice_id)}.csv"'
    return Response(body, media_type=MEDIA[form], headers=headers)


HoldStage = Literal["needs_call", "vendor_denied", "call_does_not_count", "ready_to_release", "review"]
LineKind = Literal["outside", "redirected", "twice", "different", "unseen", "unplaced", "paid_twice"]


class OpenHold(BaseModel):
    hold_id: int
    invoice_id: str = Field(..., description="The ERP invoice id: the evidence record is `/v1/finance/holds/{invoice_id}/evidence`.")
    invoice_number: str
    vendor: str
    amount: Decimal = Field(..., description="Exact, as the ledger holds it (a string in JSON): never a float.")
    currency: str
    reason: Literal["bank_details_changed", "likely_duplicate"]
    proposed_by: str
    since: datetime | None = Field(default=None, description="When the hold was recorded.")
    age_days: int | None = Field(default=None, description="Whole days since `since`; null when it is not stored.")
    stage: HoldStage = Field(..., description="Where it waits: `needs_call` (no call recorded), `vendor_denied`, `call_does_not_count` (the call fails the callback rule), `ready_to_release` (a second person may lift it), `review` (a likely duplicate: no call is needed).")
    next_step: str = Field(..., description="What a person does next, in words; the release gate's own reading of the facts.")


class LeftOutOfRun(BaseModel):
    invoice_id: str
    invoice_number: str
    vendor: str
    amount: Decimal
    currency: str
    why: str


class LastRun(BaseModel):
    id: str
    prepared_by: str
    prepared_at: datetime
    execute_on: date
    payments: int = Field(..., description="How many payments the bank file asks for.")
    totals: dict[str, Decimal] = Field(..., description="The file's amount per currency: amounts in two currencies are never added together.")
    left_out: list[LeftOutOfRun] = Field(..., description="The invoices the screen kept out of the file, each with the reason.")


class BankCheckLine(BaseModel):
    kind: LineKind
    posted: date | None = None
    who: str = Field(..., description="The other side's name as the bank prints it: the bank's text, not ours.")
    amount: Decimal
    currency: str
    note: str


class BankCheck(BaseModel):
    first: date
    last: date
    how: str = Field(..., description="Why this period: the month so far, up to the latest bank line.")
    money_out: int = Field(..., description="Money-out lines in the period the trace looked at.")
    traced: int = Field(..., description="Lines a run asked for, at the amount and the account it asked.")
    account_unchecked: int = Field(..., description="Traced lines whose bank prints no account for the other side: matched, not checked to where the money went.")
    other_out: int = Field(..., description="Money out to someone who is not a vendor (payroll, tax, a fee): counted, not judged.")
    counts: dict[LineKind, int] = Field(..., description="The whole count per kind; `lines` lists at most ten of each.")
    lines: list[BankCheckLine]


class FinanceOverview(BaseModel):
    generated_at: datetime
    holds: list[OpenHold] = Field(..., description="Every open hold, oldest first.")
    last_run: LastRun | None = Field(default=None, description="Null before the first payment run is prepared.")
    bank_check: BankCheck | None = Field(default=None, description="Null while no bank line is loaded: there is nothing to trace, which is not the same as nothing wrong.")


@router.get(
    "/v1/finance/overview",
    response_model=FinanceOverview,
    responses={403: {"description": "The caller is not staff."}, 404: {"description": "The finance domain is not enabled."}},
)
async def finance_overview(ctx: SecurityCtx = Depends(get_staff_ctx)) -> FinanceOverview:
    """What shows the payment control working: the open holds with their age and the step each waits at, the last payment run with what it left out and why, and the month so far's money-out
    lines traced back to the runs (paid outside any run, to another account, twice, or never seen). Every figure is read from what the control recorded and counted by its rules; none is written by a
    model. Only the caller's own tenant is read."""
    if not is_enabled("finance", settings):
        raise HTTPException(404, "The finance domain is not enabled on this deployment.")
    got = await usecases.overview(ctx["tenant"], datetime.now(UTC))
    return FinanceOverview.model_validate(got, from_attributes=True)
