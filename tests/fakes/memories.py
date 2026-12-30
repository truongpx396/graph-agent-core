"""Fakes for `PersonMemories` and `MemorySuggestionStore` (`app/ports/outbound/memories.py`, `memory_suggestions.py`)."""
from datetime import UTC, datetime, timedelta
from typing import Any

from app.ports.outbound.memory_suggestions import Suggestion


class InMemoryPersonMemories:
    def __init__(self) -> None:
        self.saved: dict[tuple[str, str, str], str] = {}
        self.fail: Exception | None = None

    async def add(self, ctx, memory_id, content, created_at) -> None:
        if self.fail:
            raise self.fail
        self.saved[(ctx["tenant"], ctx["principal"], memory_id)] = content

    async def forget(self, ctx, memory_id) -> int:
        if self.fail:
            raise self.fail
        return 0 if self.saved.pop((ctx["tenant"], ctx["principal"], memory_id), None) is None else 1


class InMemoryMemorySuggestionStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.looks: dict[tuple[str, str], dict[str, Any]] = {}

    async def read_up_to(self, tenant, thread_id) -> str | None:
        return self.looks.get((tenant, thread_id), {}).get("read_up_to")

    async def claim_look(self, tenant, thread_id, every_minutes) -> bool:
        now, last = datetime.now(UTC), self.looks.get((tenant, thread_id))
        if last and last["at"] > now - timedelta(minutes=every_minutes):
            return False
        self.looks[(tenant, thread_id)] = {"read_up_to": None, **(last or {}), "at": now}
        return True

    async def finish_look(self, *, tenant, principal, domain, thread_id, read_up_to, found) -> int:
        if (tenant, thread_id) not in self.looks:
            return 0
        self.looks[(tenant, thread_id)]["read_up_to"] = read_up_to
        new = [item for item in found if (tenant, item.id) not in self.rows]
        for item in new:
            self.rows[(tenant, item.id)] = {"principal": principal, "domain": domain, "thread_id": thread_id, "item": item, "state": "open"}
        return len(new)

    async def list_open(self, tenant, principal, thread_id) -> list[Suggestion]:
        return [r["item"] for (t, _), r in self.rows.items() if (t, r["principal"], r["thread_id"], r["state"]) == (tenant, principal, thread_id, "open")]

    async def recent_facts(self, tenant, principal, limit) -> list[str]:
        return [r["item"].fact for (t, _), r in reversed(self.rows.items()) if (t, r["principal"]) == (tenant, principal)][:limit]

    async def get(self, tenant, principal, thread_id, suggestion_id) -> Suggestion | None:
        row = self.rows.get((tenant, suggestion_id))
        return row["item"] if row and (row["principal"], row["thread_id"]) == (principal, thread_id) else None

    async def answer(self, tenant, principal, suggestion_id, state) -> None:
        self.rows[(tenant, suggestion_id)]["state"] = state

    async def delete_thread(self, tenant, thread_id) -> None:
        self.looks.pop((tenant, thread_id), None)
        for key in [k for k, r in self.rows.items() if (k[0], r["thread_id"]) == (tenant, thread_id)]:
            del self.rows[key]
