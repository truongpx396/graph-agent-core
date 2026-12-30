"""Facts suggested for a person to remember, waiting for their answer (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 223). None of them is a memory: that is `memories.py`, and only
the person's yes puts one there. Every method is scoped to the tenant, and what a person reads or answers to that person too (Principle I).
"""
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.ports.slot import Slot

State = Literal["open", "saved", "dismissed"]


@dataclass(frozen=True)
class Suggestion:
    id: str  # also the id of the memory it becomes
    fact: str
    said: str  # the person's own words it was taken from


class MemorySuggestionStore(Protocol):
    async def read_up_to(self, tenant: str, thread_id: str) -> str | None:
        """The id of the last message a look at this conversation read, None before the first."""
        ...

    async def claim_look(self, tenant: str, thread_id: str, every_minutes: int) -> bool:
        """Takes the next look at this conversation, unless one began less than `every_minutes` ago. Of two callers at once, one gets it."""
        ...

    async def finish_look(self, *, tenant: str, principal: str, domain: str, thread_id: str, read_up_to: str, found: Sequence[Suggestion]) -> int:
        """Notes how far the look read and adds what it found, together. A suggestion whose id is there already is left as it is, whatever was answered. Returns how many are new."""
        ...

    async def list_open(self, tenant: str, principal: str, thread_id: str) -> list[Suggestion]:
        """The ones this person has not answered in this conversation, oldest first."""
        ...

    async def recent_facts(self, tenant: str, principal: str, limit: int) -> list[str]:
        """What was suggested to this person lately, in any conversation and whatever they answered."""
        ...

    async def get(self, tenant: str, principal: str, thread_id: str, suggestion_id: str) -> Suggestion | None:
        ...

    async def answer(self, tenant: str, principal: str, suggestion_id: str, state: State) -> None:
        ...

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        """Forgets a deleted conversation's suggestions and looks. The memories its owner saved stay. Idempotent."""
        ...


memory_suggestion_store: Slot[MemorySuggestionStore] = Slot("memory_suggestion_store", MemorySuggestionStore)
