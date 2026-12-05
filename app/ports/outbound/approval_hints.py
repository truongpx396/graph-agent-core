"""A hint that a person has a conversation waiting for them (specs/030; docs/CHANNEL_PATTERNS.md 139).

When a turn ends at an approval, the conversation's owner can answer where they are (the chat). A channel that reaches them somewhere else (a Slack bot) needs to
know a pause exists without polling every linked person, so the worker that ended the turn says so, once, and the channel decides whether and how to tell the person.

The hint carries ids only (tenant, person, conversation, domain): what is being approved is read from the chat API as the person, through the front door, so a
hint can neither show nor decide anything. It is one-way and best-effort: nothing waits for it, a failed one is counted (`agent_approval_hint_total`) and the pause is
unaffected, and a hint nobody listens for expires. The adapter is `app/adapters/outbound/redis/approval_hints.py`.
"""
from __future__ import annotations

from typing import Protocol

from app.ports.slot import Slot


class ApprovalHints(Protocol):
    async def announce(self, tenant: str, principal: str, thread_id: str, domain: str) -> None:
        """Records that this person's conversation waits for them. Raises when it could not be recorded; the caller counts that and carries on."""
        ...


approval_hints: Slot[ApprovalHints] = Slot("approval_hints", ApprovalHints)
