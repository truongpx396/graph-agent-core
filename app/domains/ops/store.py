"""Fixed, parameterized queries against `ops_incidents`
(postgres-init/10-ops-incidents.sql) — the ops bot's incident log, so a
confirmed anomaly can be recorded durably instead of only posted as a
one-off team-channel message. No generated SQL; reuses sql_store's pooled
`appdata` connection, same discipline as support/store.py.

Tenant-scoped since postgres-init/34-ops-incidents-tenant.sql (docs/ACCESS_PATTERNS.md 155): an incident
was first only about this deployment's own telemetry, but the mail incident playbook (specs/033) writes a
tenant's customer-mail references into one. Every statement names the tenant; a row from before has none
and no read returns it.
"""
from typing import Any

from app.platform.sql_store import fetch_dicts, fetch_row, get_connection


async def log_incident(
    tenant: str, opened_by: str, summary: str, detail: str | None, tool_call_id: str | None = None
) -> int:
    """Insert one new incident, always `status='open'`. Returns the new
    incident's id (fresh, never caller-targeted).

    `tool_call_id` (postgres-init/14-tool-call-id-columns.sql) — same
    exactly-once-at-the-row shape as support/store.py::create_ticket's own
    docstring: `None` (the default) behaves exactly as before. The read-back
    of a repeated id names the tenant too, so it can only find this tenant's row."""
    sql = (
        "INSERT INTO ops_incidents (tenant, opened_by, summary, detail, tool_call_id) "
        "VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT (tool_call_id) DO NOTHING RETURNING id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, opened_by, summary, detail, tool_call_id])
        row = await cur.fetchone()
        if row is not None:
            return int(row[0])
        cur = await conn.execute(
            "SELECT id FROM ops_incidents WHERE tool_call_id = %s AND tenant = %s", [tool_call_id, tenant]
        )
        (incident_id,) = await fetch_row(cur)
        return int(incident_id)


async def list_recent_incidents(tenant: str, limit: int = 10, status: str | None = None) -> list[dict[str, Any]]:
    """This tenant's most recent incidents first, optionally narrowed to one `status`
    ('open'/'resolved'), so an investigation can check "has this happened
    before?" without digging through team-channel history."""
    sql = (
        "SELECT id, opened_by, summary, detail, status, resolution, created_at, resolved_at "
        "FROM ops_incidents WHERE tenant = %s"
    )
    params: list[Any] = [tenant]
    if status is not None:
        sql += " AND status = %s"
        params.append(status)
    sql += " ORDER BY created_at DESC LIMIT %s"
    params.append(limit)
    async with get_connection() as conn:
        cur = await conn.execute(sql, params)
        return await fetch_dicts(cur)


async def resolve_incident(tenant: str, incident_id: int, resolution: str) -> bool:
    """Marks one of this tenant's incidents resolved. Returns False if this tenant has
    no incident with that id (another tenant's number is the same as no number), so the
    tool impl can tell the model "no such incident" instead of silently no-op-ing."""
    sql = (
        "UPDATE ops_incidents SET status = 'resolved', resolution = %s, resolved_at = now() "
        "WHERE id = %s AND tenant = %s"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [resolution, incident_id, tenant])
        return cur.rowcount > 0
