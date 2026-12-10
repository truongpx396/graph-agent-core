"""Where an answer's trail is kept: the steps it showed, how long it worked, what its model calls used (docs/CHANNEL_PATTERNS.md 167).

What goes in a trail and when it is written are the application's (`app/agent/runtime/trails.py`); this is only where the rows live
(`app/adapters/outbound/postgres/trails.py`). Every method takes the tenant: a row is never read or written without it. A trail is the conversation's, so no
method takes a person. Methods raise when the store cannot be reached.
"""
from __future__ import annotations

from typing import Any, Protocol

from app.ports.slot import Slot


class AnswerTrailStore(Protocol):
    async def take_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        """Removes and returns the trail of the conversation's turn left open at an approval pause, or None."""
        ...

    async def peek_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        """The same trail as `take_open`, left where it is: what a page shows of a turn that is waiting for an approval, while it waits."""
        ...

    async def keep_open(self, tenant: str, thread_id: str, trail: dict[str, Any]) -> None:
        """Keeps the trail of a turn that paused, replacing any earlier open one: there is one open turn per conversation."""
        ...

    async def keep(self, tenant: str, thread_id: str, message_id: str, trail: dict[str, Any]) -> None:
        """Keeps one answer's trail. A second write for the same answer replaces the first."""
        ...

    async def trails(self, tenant: str, thread_id: str) -> dict[str, dict[str, Any]]:
        """Every answered trail of one conversation: `{message_id: trail}`. Not the open one."""
        ...

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        """Removes every trail of one conversation, the open one included: they go when the conversation goes. Idempotent."""
        ...


answer_trails: Slot[AnswerTrailStore] = Slot("answer_trails", AnswerTrailStore)
