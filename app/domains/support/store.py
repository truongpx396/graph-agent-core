"""Fixed, parameterized queries against `support_tickets`/
`support_ticket_comments` (postgres-init/07-support-tickets.sql,
15-append-notes-as-rows.sql) — the support copilot's system of record. No
generated SQL, every query explicitly `WHERE tenant = %s`, reusing
sql_store's pooled `appdata` connection.
"""
from typing import Any

from app.platform.sql_store import fetch_dict, fetch_dicts, fetch_row, get_connection


async def create_ticket(
    tenant: str,
    requester: str,
    subject: str,
    description: str,
    priority: str,
    tool_call_id: str | None = None,
    escalation_reason: str | None = None,
) -> int:
    """Insert one new ticket: `status='open'`, or `'escalated'` with its reason when `escalation_reason` is given.
    Returns the new ticket's id (fresh, never caller-targeted). One INSERT for both, so a ticket that has to reach a
    person is never left open by a second step that failed or was given the wrong number (TOOL_PATTERNS.md 110).

    `tool_call_id` (postgres-init/14-tool-call-id-columns.sql), when given,
    makes this call exactly-once at the ROW level via `ON CONFLICT DO
    NOTHING` — closes tool_call_dedup's own accepted "result IS NULL, run
    fn() again" race (see that table's own docstring) one layer down: even
    if `idempotent()` runs `_create_ticket_impl` twice for the SAME
    tool_call_id, only the first INSERT actually lands here; the second
    reads back and returns THAT ticket's id instead of creating a
    duplicate. `None` (the default) behaves exactly as before — no
    conflict target ever matches a NULL column under standard SQL UNIQUE
    semantics, so any caller not passing one is unaffected."""
    sql = (
        "INSERT INTO support_tickets (tenant, requester, subject, description, priority, status, escalation_reason, tool_call_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (tool_call_id) DO NOTHING RETURNING id"
    )
    status = "open" if escalation_reason is None else "escalated"
    async with get_connection() as conn:
        cur = await conn.execute(
            sql, [tenant, requester, subject, description, priority, status, escalation_reason, tool_call_id]
        )
        row = await cur.fetchone()
        if row is not None:
            return int(row[0])
        # Lost the race (or genuinely re-ran under the same tool_call_id) —
        # the winning INSERT already committed; hand back ITS id instead of
        # creating a second ticket. tool_call_id is never None here: a
        # conflict can only fire for a real (non-NULL) unique value.
        cur = await conn.execute(
            "SELECT id FROM support_tickets WHERE tool_call_id = %s", [tool_call_id]
        )
        (ticket_id,) = await fetch_row(cur)
        return int(ticket_id)


def _own(requester: str | None, column: str) -> tuple[str, list[str]]:
    """The predicate that keeps a ticket number from reaching another person's ticket: a fixed fragment and its one parameter, or nothing for the team (`requester=None`)."""
    return ("", []) if requester is None else (f" AND {column} = %s", [requester])


async def get_ticket(tenant: str, ticket_id: int, *, requester: str | None) -> dict[str, Any] | None:
    """One ticket, scoped to `tenant` and, unless `requester` is None, to the person who opened it: a ticket id from another tenant or another
    requester returns None, never that row, and the caller cannot tell which (pattern 170).

    `notes` is computed here, not stored: `STRING_AGG` flattens every
    `support_ticket_comments` row for this ticket into the SAME single
    newest-last string shape the old appended-TEXT-column `notes` used to
    be (`add_comment`'s own docstring explains why that column became
    rows), so `tools.py::_check_ticket_status_impl` needed no change at
    all — it still just reads `ticket["notes"]`. `GROUP BY t.id` is valid
    with every other `t.*` column un-aggregated because grouping by a
    primary key functionally determines the rest of that same row
    (standard Postgres behavior, not a correctness gap). The `LEFT JOIN`
    (not `INNER`) is what lets a ticket with zero comments still return a
    row, with `notes` coming back `NULL` — same as the old column's
    default."""
    own, own_params = _own(requester, "t.requester")
    sql = (
        "SELECT t.id, t.tenant, t.requester, t.subject, t.description, t.priority, "
        "t.status, t.escalation_reason, t.created_at, t.updated_at, "
        "STRING_AGG(c.comment, E'\\n' ORDER BY c.created_at) AS notes "
        "FROM support_tickets t "
        "LEFT JOIN support_ticket_comments c ON c.ticket_id = t.id AND c.tenant = t.tenant "
        f"WHERE t.tenant = %s AND t.id = %s{own} "
        "GROUP BY t.id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, ticket_id, *own_params])
        return await fetch_dict(cur)


async def list_tickets_for_requester(tenant: str, requester: str, limit: int = 10) -> list[dict[str, Any]]:
    """A customer's own tickets, most recent first, so they don't need to
    already know a ticket number. Scoped to `tenant` AND `requester` —
    the same scope `get_ticket` now has for a customer."""
    sql = (
        "SELECT id, subject, priority, status, created_at FROM support_tickets "
        "WHERE tenant = %s AND requester = %s ORDER BY created_at DESC LIMIT %s"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, requester, limit])
        return await fetch_dicts(cur)


async def list_team_tickets(tenant: str, limit: int = 25) -> list[dict[str, Any]]:
    """The team's view: the tenant's newest tickets of every requester, so a run can see that a problem is already being tracked before it opens a second ticket for it.
    A ticket's requester is whoever's identity ran the write (the approver who answered), not the customer who wrote, so a lookup by requester cannot answer that."""
    sql = "SELECT id, subject, priority, status, created_at FROM support_tickets WHERE tenant = %s ORDER BY created_at DESC, id DESC LIMIT %s"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, limit])
        return await fetch_dicts(cur)


async def escalate_ticket(tenant: str, ticket_id: int, reason: str, *, requester: str | None) -> bool:
    """Marks a ticket escalated. Returns False if no ticket with that id
    exists for this tenant and requester (None: any), so the tool impl can
    tell the model "no such ticket" instead of silently no-op-ing."""
    own, own_params = _own(requester, "requester")
    sql = (
        "UPDATE support_tickets SET status = 'escalated', escalation_reason = %s, "
        f"updated_at = now() WHERE tenant = %s AND id = %s{own}"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [reason, tenant, ticket_id, *own_params])
        return cur.rowcount > 0


async def add_comment(
    tenant: str, ticket_id: int, comment: str, tool_call_id: str | None = None, *, requester: str | None
) -> bool:
    """Inserts one new comment row for `ticket_id`, scoped to `tenant` and,
    unless `requester` is None, to the person who opened the ticket.
    Returns False if no ticket with that id exists for them —
    checked explicitly, rather than relying on the FK, so a bad id never
    even attempts the insert.

    `tool_call_id` (postgres-init/15-append-notes-as-rows.sql) makes a
    genuine replay under the same id a no-op (`ON CONFLICT DO NOTHING`)
    instead of a second, duplicated comment — the same exactly-once-at-
    the-row shape `create_ticket`'s own docstring explains, finally
    reachable here now that each comment is its own row instead of text
    appended onto a shared column. `None` (the default) behaves exactly
    as before.

    The insert and the `updated_at` bump below are both inside this ONE
    `async with get_connection()` block on purpose — that block IS a
    transaction (see get_connection's own docstring), so the two commit
    or roll back together with no explicit `BEGIN`/`COMMIT` needed."""
    own, own_params = _own(requester, "requester")
    async with get_connection() as conn:
        cur = await conn.execute(
            f"SELECT id FROM support_tickets WHERE tenant = %s AND id = %s{own}", [tenant, ticket_id, *own_params]
        )
        if await cur.fetchone() is None:
            return False
        await conn.execute(
            "INSERT INTO support_ticket_comments (tenant, ticket_id, comment, tool_call_id) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (tool_call_id) DO NOTHING",
            [tenant, ticket_id, comment, tool_call_id],
        )
        # Preserves the old column-append version's side effect (a new
        # comment bumps the ticket's own updated_at) — harmless to redo
        # unconditionally even on a no-op conflict above.
        await conn.execute(
            "UPDATE support_tickets SET updated_at = now() WHERE tenant = %s AND id = %s",
            [tenant, ticket_id],
        )
        return True
