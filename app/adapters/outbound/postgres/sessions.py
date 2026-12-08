"""The `SessionStore` adapter (`app/ports/outbound/sessions.py`) over the appdata Postgres: the `chat_sessions` table
(postgres-init/06-chat-sessions.sql).

It is not the usage table (that one no-ops on a zero-token or rejected turn and carries no title, so a session with no billable tokens would
vanish from the switcher) and not the checkpointer's `checkpoints` table (no tenant or principal column to scope by, and a title parsed out of
its blob format would be fragile). Statements only: whether a write may fail a turn is the application's call.
"""
import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.platform.sql_store import fetch_dicts, get_connection
from app.ports.outbound.sessions import SessionRef


class PgSessionStore:
    async def touch(self, tenant: str, principal: str, thread_id: str, title: str, domain: str) -> None:
        async with get_connection() as conn:
            await conn.execute(
                "INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain) "
                "VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (thread_id) DO UPDATE SET last_active_at = now()",
                (thread_id, tenant, principal, title, domain),
            )

    async def claim(
        self, tenant: str, principal: str, thread_id: str, title: str, domain: str, *, shared: bool = False, labels: Sequence[str] = ()
    ) -> bool:
        # `ON CONFLICT DO NOTHING` makes the claim atomic: of two racers for a new id the loser blocks on the unique index until the
        # winner commits, then sees its row. `shared` is part of the creating insert only: a row that exists keeps what it was made with.
        async with get_connection() as conn:
            if shared:
                await conn.execute(
                    "INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain, shared, labels) "
                    "VALUES (%s, %s, %s, %s, %s, TRUE, %s) "
                    "ON CONFLICT (thread_id) DO NOTHING",
                    (thread_id, tenant, principal, title, domain, list(labels)),
                )
            else:
                await conn.execute(
                    "INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain) "
                    "VALUES (%s, %s, %s, %s, %s) "
                    "ON CONFLICT (thread_id) DO NOTHING",
                    (thread_id, tenant, principal, title, domain),
                )
            cur = await conn.execute(
                "SELECT 1 FROM chat_sessions WHERE thread_id = %s AND tenant = %s "
                "AND principal = %s AND domain = %s",
                (thread_id, tenant, principal, domain),
            )
            return await cur.fetchone() is not None

    async def owns(self, tenant: str, principal: str, thread_id: str, domain: str) -> bool:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT 1 FROM chat_sessions WHERE thread_id = %s AND tenant = %s "
                "AND principal = %s AND domain = %s",
                (thread_id, tenant, principal, domain),
            )
            return await cur.fetchone() is not None

    async def list(self, tenant: str, principal: str, domain: str | None) -> list[dict[str, Any]]:
        async with get_connection() as conn:
            if domain is None:
                cur = await conn.execute(
                    "SELECT thread_id, title, created_at, last_active_at, domain, labels, approval_waiting IS TRUE AS waiting, stopped FROM chat_sessions "
                    "WHERE tenant = %s AND principal = %s ORDER BY last_active_at DESC",
                    (tenant, principal),
                )
            else:
                cur = await conn.execute(
                    "SELECT thread_id, title, created_at, last_active_at, labels, approval_waiting IS TRUE AS waiting, stopped FROM chat_sessions "
                    "WHERE tenant = %s AND principal = %s AND domain = %s ORDER BY last_active_at DESC",
                    (tenant, principal, domain),
                )
            return await fetch_dicts(cur)

    async def find(self, tenant: str, thread_id: str, domain: str) -> SessionRef | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT principal, shared, title FROM chat_sessions WHERE thread_id = %s AND tenant = %s AND domain = %s",
                (thread_id, tenant, domain),
            )
            row = await cur.fetchone()
            return None if row is None else SessionRef(principal=str(row[0]), shared=bool(row[1]), title=str(row[2]))

    async def list_shared(self, tenant: str, domain: str, limit: int, *, flagged_only: bool = False) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        sql = (
            "SELECT thread_id, title, created_at, last_active_at, principal, labels, approval_waiting IS TRUE AS waiting, stopped FROM chat_sessions "
            "WHERE tenant = %s AND domain = %s"
        )
        if flagged_only:
            sql += " AND shared"
        async with get_connection() as conn:
            cur = await conn.execute(sql + " ORDER BY last_active_at DESC LIMIT %s", (tenant, domain, limit))
            return await fetch_dicts(cur)

    async def list_waiting_shared(
        self, tenant: str, domains: Sequence[str], limit: int, *, flagged_domains: Sequence[str] = ()
    ) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        # The same predicate and order as `list_waiting` (its partial index, postgres-init/27), over the tenant's threads in these domains whoever owns them, and in
        # `flagged_domains` only the ones created as the team's.
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT thread_id, title, domain, last_active_at, principal, approval_waiting IS NOT NULL AS checked FROM chat_sessions "
                "WHERE tenant = %s AND (domain = ANY(%s) OR (shared AND domain = ANY(%s))) AND approval_waiting IS NOT FALSE "
                "ORDER BY approval_waiting DESC NULLS LAST, last_active_at DESC LIMIT %s",
                (tenant, list(domains), list(flagged_domains), limit),
            )
            return await fetch_dicts(cur)

    async def count_team_runs(self, tenant: str, *, since: datetime | None = None, waiting_only: bool = False) -> int:
        sql = "SELECT count(*) FROM chat_sessions WHERE tenant = %s AND shared"
        params: tuple[Any, ...] = (tenant,)
        if since is not None:
            sql += " AND created_at >= %s"
            params += (since,)
        if waiting_only:
            sql += " AND approval_waiting IS TRUE"
        async with get_connection() as conn:
            cur = await conn.execute(sql, params)
            row = await cur.fetchone()
            return 0 if row is None else int(row[0])

    async def list_expired_waiting(self, before: datetime, limit: int) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT thread_id, tenant, principal, domain, title FROM chat_sessions "
                "WHERE shared AND approval_waiting IS TRUE AND last_active_at < %s ORDER BY last_active_at, thread_id LIMIT %s",
                (before, limit),
            )
            return await fetch_dicts(cur)

    async def set_approval_waiting(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, only_unchecked: bool = False) -> None:
        # A person's own row, as ever; or (`principal` None, a shared domain only) the row of whoever owns the thread, so a teammate's turn marks the owner's.
        if principal is None:
            sql = "UPDATE chat_sessions SET approval_waiting = %s WHERE thread_id = %s AND tenant = %s AND domain = %s"
            params: tuple[Any, ...] = (waiting, thread_id, tenant, domain)
        else:
            sql = "UPDATE chat_sessions SET approval_waiting = %s WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s"
            params = (waiting, thread_id, tenant, principal, domain)
        if only_unchecked:
            sql += " AND approval_waiting IS NULL"
        async with get_connection() as conn:
            await conn.execute(sql, params)

    async def set_turn_end(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, stopped: str | None) -> None:
        if principal is None:
            sql = "UPDATE chat_sessions SET approval_waiting = %s, stopped = %s WHERE thread_id = %s AND tenant = %s AND domain = %s"
            params: tuple[Any, ...] = (waiting, stopped, thread_id, tenant, domain)
        else:
            sql = "UPDATE chat_sessions SET approval_waiting = %s, stopped = %s WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s"
            params = (waiting, stopped, thread_id, tenant, principal, domain)
        async with get_connection() as conn:
            await conn.execute(sql, params)

    async def list_waiting(self, tenant: str, principal: str, domain: str | None, limit: int) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        # `IS NOT FALSE` is the partial index's predicate (postgres-init/27): marked or never recorded. TRUE sorts first, so never-recorded rows cannot
        # push a marked one past the limit.
        sql = (
            "SELECT thread_id, title, domain, last_active_at, approval_waiting IS NOT NULL AS checked FROM chat_sessions "
            "WHERE tenant = %s AND principal = %s AND approval_waiting IS NOT FALSE"
        )
        params: tuple[Any, ...] = (tenant, principal)
        if domain is not None:
            sql += " AND domain = %s"
            params += (domain,)
        async with get_connection() as conn:
            cur = await conn.execute(sql + " ORDER BY approval_waiting DESC NULLS LAST, last_active_at DESC LIMIT %s", (*params, limit))
            return await fetch_dicts(cur)

    async def list_inactive(self, before: datetime, limit: int, after: tuple[datetime, str] | None = None) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name

        # Keyset order on (last_active_at, thread_id): stable when two threads share a timestamp, and a page never repeats a row whether or not the caller
        # deleted the last one. The table's index leads with the tenant, so this reads by time with a scan; fine for a job that runs off-peak.
        columns = "SELECT thread_id, tenant, principal, domain, last_active_at FROM chat_sessions WHERE last_active_at < %s"
        async with get_connection() as conn:
            if after is None:
                cur = await conn.execute(f"{columns} ORDER BY last_active_at, thread_id LIMIT %s", (before, limit))
            else:
                cur = await conn.execute(
                    f"{columns} AND (last_active_at, thread_id) > (%s, %s) ORDER BY last_active_at, thread_id LIMIT %s",
                    (before, after[0], after[1], limit),
                )
            return await fetch_dicts(cur)

    async def sample_active(
        self, start: datetime, end: datetime, limit: int, tenants: tuple[str, ...] = ()
    ) -> builtins.list[dict[str, Any]]:  # `list` is a method of this class: the builtin by name
        sql = "SELECT thread_id, tenant, principal, domain, last_active_at FROM chat_sessions WHERE last_active_at >= %s AND last_active_at < %s"
        params: tuple[Any, ...] = (start, end)
        if tenants:
            sql += " AND tenant = ANY(%s)"
            params += (list(tenants),)
        # random() over the window's rows: a daily off-peak job over one day's conversations, not a request-path query.
        async with get_connection() as conn:
            cur = await conn.execute(sql + " ORDER BY random() LIMIT %s", (*params, limit))
            return await fetch_dicts(cur)

    async def delete(
        self, tenant: str, principal: str, thread_id: str, domain: str, *, inactive_before: datetime | None = None
    ) -> bool:
        sql = "DELETE FROM chat_sessions WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s"
        params: tuple[Any, ...] = (thread_id, tenant, principal, domain)
        if inactive_before is not None:
            sql += " AND last_active_at < %s"
            params += (inactive_before,)
        async with get_connection() as conn:
            cur = await conn.execute(sql, params)
            return cur.rowcount > 0
