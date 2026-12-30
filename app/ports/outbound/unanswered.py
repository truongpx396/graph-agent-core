"""Where the questions an assistant could not answer are kept (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 222).

What counts as one, how its words are cleaned and who may read the list are the application's (`app/agent/runtime/unanswered.py`, `app/core/unanswered.py`); this is only
where the rows live (`app/adapters/outbound/postgres/unanswered.py`). Every method takes the tenant and filters on it inside the statement (constitution Principle I).
Methods raise when the store cannot be reached.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from app.ports.slot import Slot

# nothing_found: no document reached the answer. incomplete: documents did, without the point asked for. not_helpful: a person marked the answer down.
Reason = Literal["nothing_found", "incomplete", "not_helpful"]


@dataclass(frozen=True)
class Asked:
    """One wording (`key`) of a question in one domain, over every time it was asked and not settled."""

    domain: str
    key: str
    question: str  # its latest words
    searched_for: str | None
    reason: Reason  # the most frequent
    times: int
    people: frozenset[str]  # for counting across wordings; never leaves the application
    last_asked: datetime


class UnansweredStore(Protocol):
    async def record(
        self, *, tenant: str, principal: str, domain: str, thread_id: str, message_id: str, question: str, key: str, searched_for: str | None, reason: Reason, keep_days: int
    ) -> bool:
        """Keeps one question, and forgets the tenant's older than `keep_days`. True when it is new; a second write for the same answer changes nothing."""
        ...

    async def withdraw(self, tenant: str, thread_id: str, message_id: str) -> None:
        """Removes the row a "not helpful" mark made, when the person changed their mind. One the turn itself made stays."""
        ...

    async def list_open(self, tenant: str, domains: Sequence[str], keep_days: int, limit: int) -> list[Asked]:
        """The open questions of these domains by wording, the most asked first. `domains` empty: none, and the store is not asked."""
        ...

    async def settle(self, tenant: str, domain: str, keys: Sequence[str], until: datetime, *, settled: bool) -> int:
        """Marks these wordings settled where they were asked no later than `until`: one asked meanwhile, which the caller did not see, stays open. `settled` False takes
        back a settling of the last hour. Returns how many rows changed."""
        ...

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        """Removes every row of one conversation: they go when the conversation goes. Idempotent."""
        ...


unanswered_store: Slot[UnansweredStore] = Slot("unanswered_store", UnansweredStore)
