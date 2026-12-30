"""One person's cross-session memories, as the application writes and removes them (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 18, 33, 223). Reading them is `DocumentIndex.search`
under `Policy.lower(ctx, "memories")`.

Two callers write, and a person said yes to both: the approved `remember` tool (`app/domains/ecorp/usecases.py`) and a suggestion its owner accepted
(`app/agent/runtime/memory_suggestions.py`). Constitution Principle VI allows no third.
"""
from datetime import datetime
from typing import Protocol

from app.core.security import SecurityCtx
from app.ports.slot import Slot


class PersonMemories(Protocol):
    async def add(self, ctx: SecurityCtx, memory_id: str, content: str, created_at: datetime) -> None:
        """Stores `content` as the caller's own memory under `memory_id` (a UUID the code derives): the same id again overwrites. `created_at` is what the retention filter reads."""
        ...

    async def forget(self, ctx: SecurityCtx, memory_id: str) -> int:
        """Removes the caller's own memory with this id and returns how many went (0 when there was none). Another person's is never matched."""
        ...


person_memories: Slot[PersonMemories] = Slot("person_memories", PersonMemories)
