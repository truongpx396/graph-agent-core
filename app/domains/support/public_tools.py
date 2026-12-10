"""The tools only the customer-facing support domain has (`support-public`, docs/ACCESS_PATTERNS.md 172).

It reuses the support tools that are the caller's own business: `check_ticket_status`, `list_my_tickets` and `add_ticket_comment` (a ticket reaches only its requester, pattern
170). What it does not reuse is `create_ticket`, whose `escalation_reason` posts to the team's channel: a customer must not be able to make the operator's Slack ring, and
the approval that stands in front of an outward effect is the customer's own. `open_ticket` is the form a customer fills in: a subject and a description, a row of their own
on the team's queue, nothing else. The team triages from that queue; a refund or a legal matter is written into the subject and found there.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, tool
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.core.security import SecurityCtx, valid_ctx
from app.core.tool_idempotency import idempotent
from app.core.tool_runtime import NO_CTX_REFUSAL, arun_with_timeout
from app.domains.shared.policy import ActionAllowlistPolicy
from app.domains.support.ports import ticket_store
from app.domains.support.tools import (
    TicketPriority,
    _create_ticket_impl,
    add_ticket_comment,
    check_ticket_status,
    ctx_from_config,
    list_my_tickets,
)

PUBLIC_POLICY = ActionAllowlistPolicy(frozenset({"open_ticket", "check_ticket_status", "list_my_tickets", "add_ticket_comment"}))

_DAY = timedelta(days=1)

TOO_MANY_TICKETS = (
    "You have reached today's limit for new tickets, so I can't open another one. If this is about a ticket you already have, I can add your details to it "
    "(list your tickets to find it); otherwise please try again tomorrow."
)


class OpenTicketArgs(BaseModel):
    subject: str = Field(..., max_length=200, description="Short summary of the customer's issue. For a refund, an account or billing change, or a legal matter, start it with that word so the team sees it first.")
    description: str = Field(..., max_length=4000, description="Full description, including anything the customer already told you.")
    tool_call_id: Annotated[str, InjectedToolCallId]

    @field_validator("subject", "description")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be empty")
        return v


async def _open_ticket_impl(subject: str, description: str, ctx: SecurityCtx, tool_call_id: str) -> str:
    limit = settings.public_tickets_per_day
    if limit <= 0:
        return TOO_MANY_TICKETS
    # Newest first, so if all `limit` newest are within the day the customer has used their share. A replay of the same call never gets here: `idempotent()` answers it first.
    rows = await ticket_store.get().list_tickets_for_requester(ctx["tenant"], ctx["principal"], limit=limit)
    cutoff = datetime.now(UTC) - _DAY
    if len(rows) >= limit and all(_opened_after(row, cutoff) for row in rows):
        return TOO_MANY_TICKETS
    return await _create_ticket_impl(subject, description, TicketPriority.normal, ctx, tool_call_id, None)


def _opened_after(row: dict[str, Any], cutoff: datetime) -> bool:
    created = row.get("created_at")
    return isinstance(created, datetime) and created.astimezone(UTC) >= cutoff


@tool(args_schema=OpenTicketArgs)
async def open_ticket(subject: str, description: str, config: RunnableConfig, tool_call_id: Annotated[str, InjectedToolCallId]) -> str:
    """Open a support ticket for the current customer when the knowledge base does not resolve their issue and it needs a person to follow up. This is the only way to reach
    the support team: say plainly that a ticket was opened and give its number, and never promise a refund, a change to their account or a time."""
    ctx = ctx_from_config(config)
    if not valid_ctx(ctx) or not PUBLIC_POLICY.permit("open_ticket", ctx):
        return NO_CTX_REFUSAL
    return await idempotent(
        tool_call_id=tool_call_id,
        ctx=ctx,
        config=config,
        tool_name="open_ticket",
        fn=lambda: arun_with_timeout(_open_ticket_impl, subject, description, ctx, tool_call_id),
    )


TOOLS = [open_ticket, check_ticket_status, list_my_tickets, add_ticket_comment]

TOOL_CAPABILITIES = {
    "open_ticket": "mutating",
    "check_ticket_status": "read_only",
    "list_my_tickets": "read_only",
    "add_ticket_comment": "mutating",
}
