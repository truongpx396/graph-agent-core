"""The `NoticeStore` adapter (`app/ports/outbound/notices.py`) over the appdata Postgres: `team_notices` (postgres-init/36-team-notices.sql). Statements only; the
tenant is in every one of them."""
from collections.abc import Sequence
from typing import cast

from app.platform.sql_store import fetch_dicts, get_connection
from app.ports.outbound.notices import KEEP_DAYS, Notice, Severity


class PgNoticeStore:
    async def record(self, tenant: str, domain: str | None, channel: str, severity: Severity, text: str, thread_id: str | None) -> None:
        async with get_connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO team_notices (tenant, domain, channel, severity, text, thread_id) VALUES (%s, %s, %s, %s, %s, %s)",
                (tenant, domain, channel, severity, text, thread_id),
            )
            # The cleanup rides on the write, so no job has to remember it; the index (tenant, created_at) bounds it to this tenant's oldest rows.
            await conn.execute("DELETE FROM team_notices WHERE tenant = %s AND created_at < now() - make_interval(days => %s)", (tenant, KEEP_DAYS))

    async def list_for(self, tenant: str, domains: Sequence[str], limit: int) -> list[Notice]:
        if not domains:
            return []
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT id, domain, channel, severity, text, thread_id, created_at FROM team_notices "
                "WHERE tenant = %s AND (domain = ANY(%s) OR domain IS NULL) "
                "ORDER BY (severity = 'critical') DESC, created_at DESC LIMIT %s",
                (tenant, list(domains), limit),
            )
            return [
                Notice(int(r["id"]), r["domain"], str(r["channel"]), cast(Severity, r["severity"]), str(r["text"]), r["thread_id"], r["created_at"])
                for r in await fetch_dicts(cur)
            ]
