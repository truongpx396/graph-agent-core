"""The `AnswerTrailStore` adapter (`app/ports/outbound/trails.py`) over the appdata Postgres: the `answer_trails` table (postgres-init/38-answer-trails.sql).

Statements only: what a trail holds and when it is written is the application's (`app/agent/runtime/trails.py`). The open turn is the row whose `message_id`
is '': a convention of this table, not of the port."""
from typing import Any

from psycopg.types.json import Jsonb

from app.platform.sql_store import get_connection

OPEN = ""


class PgAnswerTrailStore:
    async def take_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "DELETE FROM answer_trails WHERE tenant = %s AND thread_id = %s AND message_id = %s RETURNING trail", (tenant, thread_id, OPEN)
            )
            row = await cur.fetchone()
            return dict(row[0]) if row else None

    async def peek_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        async with get_connection() as conn:
            cur = await conn.execute("SELECT trail FROM answer_trails WHERE tenant = %s AND thread_id = %s AND message_id = %s", (tenant, thread_id, OPEN))
            row = await cur.fetchone()
            return dict(row[0]) if row else None

    async def keep_open(self, tenant: str, thread_id: str, trail: dict[str, Any]) -> None:
        await self.keep(tenant, thread_id, OPEN, trail)

    async def keep(self, tenant: str, thread_id: str, message_id: str, trail: dict[str, Any]) -> None:
        async with get_connection() as conn:
            await conn.execute(
                "INSERT INTO answer_trails (tenant, thread_id, message_id, trail) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (tenant, thread_id, message_id) DO UPDATE SET trail = EXCLUDED.trail, recorded_at = now()",
                (tenant, thread_id, message_id, Jsonb(trail)),
            )

    async def trails(self, tenant: str, thread_id: str) -> dict[str, dict[str, Any]]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT message_id, trail FROM answer_trails WHERE tenant = %s AND thread_id = %s AND message_id <> %s", (tenant, thread_id, OPEN)
            )
            return {str(message_id): dict(trail) for message_id, trail in await cur.fetchall()}

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        async with get_connection() as conn:
            await conn.execute("DELETE FROM answer_trails WHERE tenant = %s AND thread_id = %s", (tenant, thread_id))
