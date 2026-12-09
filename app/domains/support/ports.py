"""The support copilot's system of record: tickets and their comments.

Every method takes the tenant and scopes its statement by it; the tenant comes from the caller's `SecurityCtx`, never from the model. A method that takes a ticket
number (`get_ticket`, `escalate_ticket`, `add_comment`) also takes `requester`, a keyword with no default: a number is a reference the model passes, so without it any person
of the tenant could read or write another's ticket by counting (pattern 170). `requester=None` means every requester's tickets, and only a caller the team role vouches for
passes it. The two writes
(`create_ticket`, `add_comment`) take the provider's `tool_call_id` and the store makes them exactly-once at the ROW level (`tool_call_id UNIQUE` +
`ON CONFLICT DO NOTHING`), one layer below the tool-level `idempotent()` claim (constitution Principle IV). A comment is its own row, never text
appended onto a column. The Postgres adapter is `app/domains/support/store.py`.
"""
from __future__ import annotations

from typing import Any, Protocol

from app.ports.slot import Slot


class TicketStore(Protocol):
    async def create_ticket(
        self, tenant: str, requester: str, subject: str, description: str, priority: str, tool_call_id: str | None = None,
        escalation_reason: str | None = None,
    ) -> int:
        """Inserts a new ticket, `open` or (with an `escalation_reason`) already `escalated`, and returns its id (fresh, never caller-targeted). With a
        `tool_call_id`, a replay returns the ticket the first call made."""
        ...

    async def get_ticket(self, tenant: str, ticket_id: int, *, requester: str | None) -> dict[str, Any] | None:
        """The ticket, or None when it does not exist in this tenant OR belongs to another requester: the two are indistinguishable on purpose."""
        ...

    async def list_tickets_for_requester(self, tenant: str, requester: str, limit: int = 10) -> list[dict[str, Any]]: ...

    async def list_team_tickets(self, tenant: str, limit: int = 25) -> list[dict[str, Any]]:
        """The tenant's most recent tickets whoever asked, newest first. Only for the team's own tools (their callers are role-checked): `list_tickets_for_requester` is the customer's view."""
        ...

    async def escalate_ticket(self, tenant: str, ticket_id: int, reason: str, *, requester: str | None) -> bool:
        """True if the ticket exists in this tenant, is the `requester`'s (any, for None) and was escalated."""
        ...

    async def add_comment(
        self, tenant: str, ticket_id: int, comment: str, tool_call_id: str | None = None, *, requester: str | None
    ) -> bool:
        """True if the ticket exists in this tenant, is the `requester`'s (any, for None) and the comment was recorded (once per `tool_call_id`)."""
        ...


ticket_store: Slot[TicketStore] = Slot("ticket_store", TicketStore)
