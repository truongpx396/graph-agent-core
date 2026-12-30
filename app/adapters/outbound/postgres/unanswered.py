"""The `UnansweredStore` adapter (`app/ports/outbound/unanswered.py`) over the appdata Postgres: `unanswered_questions` (postgres-init/51-unanswered-questions.sql).
Statements only; the tenant is in every one of them."""
from collections.abc import Sequence
from datetime import datetime
from typing import cast

from app.platform.sql_store import fetch_dicts, get_connection
from app.ports.outbound.unanswered import Asked, Reason


class PgUnansweredStore:
    async def record(
        self, *, tenant: str, principal: str, domain: str, thread_id: str, message_id: str, question: str, key: str, searched_for: str | None, reason: Reason, keep_days: int
    ) -> bool:
        async with get_connection() as conn, conn.transaction():
            cur = await conn.execute(
                "INSERT INTO unanswered_questions (tenant, thread_id, message_id, principal, domain, question, question_key, searched_for, reason) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (tenant, thread_id, message_id) DO NOTHING",
                (tenant, thread_id, message_id, principal, domain, question, key, searched_for, reason),
            )
            is_new = cur.rowcount == 1
            # The cleanup rides on the write, so no job has to remember it; the index (tenant, asked_at) bounds it to this tenant's oldest rows.
            await conn.execute("DELETE FROM unanswered_questions WHERE tenant = %s AND asked_at < now() - make_interval(days => %s)", (tenant, keep_days))
            return is_new

    async def withdraw(self, tenant: str, thread_id: str, message_id: str) -> None:
        async with get_connection() as conn:
            await conn.execute(
                "DELETE FROM unanswered_questions WHERE tenant = %s AND thread_id = %s AND message_id = %s AND reason = 'not_helpful'", (tenant, thread_id, message_id)
            )

    async def list_open(self, tenant: str, domains: Sequence[str], keep_days: int, limit: int) -> list[Asked]:
        if not domains:
            return []
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT domain, question_key, (array_agg(question ORDER BY asked_at DESC))[1] AS question, "
                "(array_agg(searched_for ORDER BY asked_at DESC) FILTER (WHERE searched_for IS NOT NULL))[1] AS searched_for, "
                "mode() WITHIN GROUP (ORDER BY reason) AS reason, count(*) AS times, array_agg(DISTINCT principal) AS people, max(asked_at) AS last_asked "
                "FROM unanswered_questions "
                "WHERE tenant = %s AND domain = ANY(%s) AND settled_at IS NULL AND asked_at >= now() - make_interval(days => %s) "
                "GROUP BY domain, question_key ORDER BY times DESC, last_asked DESC LIMIT %s",
                (tenant, list(domains), keep_days, limit),
            )
            return [
                Asked(
                    domain=str(r["domain"]),
                    key=str(r["question_key"]),
                    question=str(r["question"]),
                    searched_for=r["searched_for"],
                    reason=cast(Reason, r["reason"]),
                    times=int(r["times"]),
                    people=frozenset(r["people"]),
                    last_asked=r["last_asked"],
                )
                for r in await fetch_dicts(cur)
            ]

    async def settle(self, tenant: str, domain: str, keys: Sequence[str], until: datetime, *, settled: bool) -> int:
        # Taking it back reopens what was settled just now, not what was settled for good the last time the question came up.
        change = "settled_at = now() WHERE settled_at IS NULL" if settled else "settled_at = NULL WHERE settled_at > now() - interval '1 hour'"
        async with get_connection() as conn:
            cur = await conn.execute(
                f"UPDATE unanswered_questions SET {change} AND tenant = %s AND domain = %s AND question_key = ANY(%s) AND asked_at <= %s",
                (tenant, domain, list(keys), until),
            )
            return cur.rowcount

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        async with get_connection() as conn:
            await conn.execute("DELETE FROM unanswered_questions WHERE tenant = %s AND thread_id = %s", (tenant, thread_id))
