"""The `MemorySuggestionStore` adapter (`app/ports/outbound/memory_suggestions.py`) over the appdata Postgres: `memory_suggestions` and `memory_looks`
(postgres-init/52-memory-suggestions.sql). Statements only; the tenant is in every one of them."""
from collections.abc import Sequence

from app.platform.sql_store import fetch_dicts, get_connection
from app.ports.outbound.memory_suggestions import State, Suggestion


class PgMemorySuggestionStore:
    async def read_up_to(self, tenant: str, thread_id: str) -> str | None:
        async with get_connection() as conn:
            cur = await conn.execute("SELECT read_up_to FROM memory_looks WHERE tenant = %s AND thread_id = %s", (tenant, thread_id))
            rows = await fetch_dicts(cur)
            return rows[0]["read_up_to"] if rows else None

    async def claim_look(self, tenant: str, thread_id: str, every_minutes: int) -> bool:
        async with get_connection() as conn:
            cur = await conn.execute(
                "INSERT INTO memory_looks (tenant, thread_id) VALUES (%s, %s) ON CONFLICT (tenant, thread_id) DO UPDATE SET looked_at = now() "
                "WHERE memory_looks.looked_at <= now() - make_interval(mins => %s)",
                (tenant, thread_id, every_minutes),
            )
            return cur.rowcount == 1

    async def finish_look(self, *, tenant: str, principal: str, domain: str, thread_id: str, read_up_to: str, found: Sequence[Suggestion]) -> int:
        added = 0
        async with get_connection() as conn, conn.transaction():
            # No row: the conversation was deleted while the model was reading it, and nothing of it may come back.
            cur = await conn.execute("UPDATE memory_looks SET read_up_to = %s WHERE tenant = %s AND thread_id = %s", (read_up_to, tenant, thread_id))
            for item in found if cur.rowcount == 1 else ():
                cur = await conn.execute(
                    "INSERT INTO memory_suggestions (tenant, id, principal, domain, thread_id, fact, said) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (tenant, id) DO NOTHING",
                    (tenant, item.id, principal, domain, thread_id, item.fact, item.said),
                )
                added += cur.rowcount
        return added

    async def list_open(self, tenant: str, principal: str, thread_id: str) -> list[Suggestion]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT id, fact, said FROM memory_suggestions WHERE tenant = %s AND principal = %s AND thread_id = %s AND state = 'open' ORDER BY created_at, id",
                (tenant, principal, thread_id),
            )
            return [Suggestion(**row) for row in await fetch_dicts(cur)]

    async def recent_facts(self, tenant: str, principal: str, limit: int) -> list[str]:
        async with get_connection() as conn:
            cur = await conn.execute("SELECT fact FROM memory_suggestions WHERE tenant = %s AND principal = %s ORDER BY created_at DESC LIMIT %s", (tenant, principal, limit))
            return [str(row["fact"]) for row in await fetch_dicts(cur)]

    async def get(self, tenant: str, principal: str, thread_id: str, suggestion_id: str) -> Suggestion | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT id, fact, said FROM memory_suggestions WHERE tenant = %s AND principal = %s AND thread_id = %s AND id = %s", (tenant, principal, thread_id, suggestion_id)
            )
            rows = await fetch_dicts(cur)
            return Suggestion(**rows[0]) if rows else None

    async def answer(self, tenant: str, principal: str, suggestion_id: str, state: State) -> None:
        async with get_connection() as conn:
            await conn.execute("UPDATE memory_suggestions SET state = %s WHERE tenant = %s AND principal = %s AND id = %s", (state, tenant, principal, suggestion_id))

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        async with get_connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM memory_looks WHERE tenant = %s AND thread_id = %s", (tenant, thread_id))
            await conn.execute("DELETE FROM memory_suggestions WHERE tenant = %s AND thread_id = %s", (tenant, thread_id))
