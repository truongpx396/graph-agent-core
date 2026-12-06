"""The statements `PgSessionStore` runs for shared conversations (specs/031): who owns a thread, the team's list, the team's waiting pauses, and the mark a teammate's turn leaves.

These pin the SQL text and parameters (a fake connection cannot prove a real constraint or index: `tests/integration/test_approval_mark_real_postgres.py` runs the mark against
Postgres). What matters here is that every statement is scoped to the TENANT inside the query, as a pre-filter, and that a person's own mark never loses its owner."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.adapters.outbound.postgres import sessions as pg_sessions

LAST = datetime(2026, 12, 1, tzinfo=UTC)


class _Cursor:
    def __init__(self, rows, columns):
        self._rows = rows
        self.description = [type("Col", (), {"name": c}) for c in columns]

    async def fetchall(self):
        return self._rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None


class _Connection:
    def __init__(self, rows=(), columns=()):
        self.calls: list[tuple[str, tuple]] = []
        self._rows, self._columns = list(rows), columns

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._rows, self._columns)


def _bind(monkeypatch, connection):
    @asynccontextmanager
    async def get_connection():
        yield connection

    monkeypatch.setattr(pg_sessions, "get_connection", get_connection)


async def test_the_owner_is_looked_up_inside_the_callers_tenant_and_domain(monkeypatch):
    connection = _Connection(rows=[("alice",)])
    _bind(monkeypatch, connection)

    owner = await pg_sessions.PgSessionStore().find("acme", "team-1", "inbox")

    ((sql, params),) = connection.calls
    assert sql == "SELECT principal FROM chat_sessions WHERE thread_id = %s AND tenant = %s AND domain = %s"
    assert params == ("team-1", "acme", "inbox")
    assert owner == "alice"


async def test_no_such_thread_in_this_tenant_is_none_not_an_error(monkeypatch):
    _bind(monkeypatch, _Connection(rows=[]))

    assert await pg_sessions.PgSessionStore().find("acme", "someone-elses", "inbox") is None


async def test_the_teams_list_is_the_tenants_threads_in_one_domain_newest_first_and_bounded(monkeypatch):
    columns = ("thread_id", "title", "created_at", "last_active_at", "principal")
    connection = _Connection(rows=[("team-1", "t", LAST, LAST, "alice")], columns=columns)
    _bind(monkeypatch, connection)

    rows = await pg_sessions.PgSessionStore().list_shared("acme", "inbox", 100)

    ((sql, params),) = connection.calls
    assert sql.endswith("WHERE tenant = %s AND domain = %s ORDER BY last_active_at DESC LIMIT %s")
    assert params == ("acme", "inbox", 100)
    assert rows[0]["principal"] == "alice"


async def test_the_teams_waiting_list_keeps_the_predicate_and_order_of_a_persons_own(monkeypatch):
    columns = ("thread_id", "title", "domain", "last_active_at", "principal", "checked")
    connection = _Connection(rows=[("team-1", "t", "inbox", LAST, "alice", True)], columns=columns)
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().list_waiting_shared("acme", ["inbox", "ops-mail"], 50)

    ((sql, params),) = connection.calls
    assert "WHERE tenant = %s AND domain = ANY(%s) AND approval_waiting IS NOT FALSE" in sql, "the partial index's predicate (postgres-init/27)"
    assert sql.endswith("ORDER BY approval_waiting DESC NULLS LAST, last_active_at DESC LIMIT %s")
    assert params == ("acme", ["inbox", "ops-mail"], 50)


async def test_a_persons_own_mark_still_names_its_owner(monkeypatch):
    connection = _Connection()
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().set_approval_waiting("acme", "alice", "t1", "support", waiting=True)

    ((sql, params),) = connection.calls
    assert sql == "UPDATE chat_sessions SET approval_waiting = %s WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s"
    assert params == (True, "t1", "acme", "alice", "support")


async def test_a_mark_by_whoever_owns_it_is_still_scoped_to_the_tenant_and_domain(monkeypatch):
    """A teammate's turn marks the owner's row (`principal` None). It is still one tenant's thread in one domain, never a write across either."""
    connection = _Connection()
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().set_approval_waiting("acme", None, "team-1", "inbox", waiting=True, only_unchecked=True)

    ((sql, params),) = connection.calls
    assert sql == "UPDATE chat_sessions SET approval_waiting = %s WHERE thread_id = %s AND tenant = %s AND domain = %s AND approval_waiting IS NULL"
    assert params == (True, "team-1", "acme", "inbox")
