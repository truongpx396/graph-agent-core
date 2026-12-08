"""The statements `PgSessionStore` runs for shared conversations (specs/031, specs/032): who owns a thread and whether it is the team's, the team's list, the team's waiting pauses, the
caps on system runs, the expiry sweep, and the mark a teammate's turn leaves.

These pin the SQL text and parameters (a fake connection cannot prove a real constraint or index: `tests/integration/test_approval_mark_real_postgres.py` runs the mark against
Postgres). What matters here is that every statement is scoped to the TENANT inside the query, as a pre-filter, and that a person's own mark never loses its owner."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.adapters.outbound.postgres import sessions as pg_sessions
from app.ports.outbound.sessions import SessionRef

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
    connection = _Connection(rows=[("alice", True, "support-tier1-triage · 18c2")])
    _bind(monkeypatch, connection)

    ref = await pg_sessions.PgSessionStore().find("acme", "team-1", "inbox")

    ((sql, params),) = connection.calls
    assert sql == "SELECT principal, shared, title FROM chat_sessions WHERE thread_id = %s AND tenant = %s AND domain = %s"
    assert params == ("team-1", "acme", "inbox")
    assert ref == SessionRef(principal="alice", shared=True, title="support-tier1-triage · 18c2")


async def test_a_persons_own_thread_is_not_flagged_as_the_teams(monkeypatch):
    _bind(monkeypatch, _Connection(rows=[("alice", False, "hello")]))

    ref = await pg_sessions.PgSessionStore().find("acme", "mine", "support")

    assert ref == SessionRef(principal="alice", shared=False, title="hello")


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
    assert "WHERE tenant = %s AND (domain = ANY(%s) OR (shared AND domain = ANY(%s))) AND approval_waiting IS NOT FALSE" in sql, "the partial index's predicate (postgres-init/27)"
    assert sql.endswith("ORDER BY approval_waiting DESC NULLS LAST, last_active_at DESC LIMIT %s")
    assert params == ("acme", ["inbox", "ops-mail"], [], 50)


async def test_a_domain_shared_only_for_system_runs_lists_only_the_conversations_they_created(monkeypatch):
    """A person's own conversation in `support` must never be in the team's list because the domain is one runs start in (the flag, not the domain, opens it)."""
    columns = ("thread_id", "title", "created_at", "last_active_at", "principal")
    connection = _Connection(rows=[], columns=columns)
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().list_shared("acme", "support", 100, flagged_only=True)
    await pg_sessions.PgSessionStore().list_waiting_shared("acme", [], 50, flagged_domains=["support"])

    (listed, _), (waiting, waiting_params) = connection.calls
    assert listed.endswith("WHERE tenant = %s AND domain = %s AND shared ORDER BY last_active_at DESC LIMIT %s")
    assert "(shared AND domain = ANY(%s))" in waiting
    assert waiting_params == ("acme", [], ["support"], 50)


async def test_the_teams_conversations_are_created_flagged_only_when_the_caller_says_so(monkeypatch):
    connection = _Connection(rows=[(1,)])
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().claim("acme", "svc-mail", "run-1", "Mail triage", "support", shared=True, labels=("urgent", "has_attachment"))
    await pg_sessions.PgSessionStore().claim("acme", "alice", "mine", "hello", "support", labels=("urgent",))

    flagged, _check, plain, _check2 = connection.calls
    assert "(thread_id, tenant, principal, title, domain, shared, labels)" in flagged[0] and "TRUE" in flagged[0]
    assert flagged[1][-1] == ["urgent", "has_attachment"], "the run's labels are written with it, once"
    assert "shared" not in plain[0] and "labels" not in plain[0], "a person's own conversation is created exactly as before: no labels, whatever is passed"


async def test_a_conversation_never_changes_from_the_persons_own_to_the_teams(monkeypatch):
    """The flag is written on the creating insert only: a second claim of an existing id does nothing to the row, so nothing a later request sends can turn a person's own
    conversation into one the team may open."""
    connection = _Connection(rows=[(1,)])
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().claim("acme", "alice", "mine", "hello", "support", shared=True)

    insert = connection.calls[0][0]
    assert insert.endswith("ON CONFLICT (thread_id) DO NOTHING")


async def test_the_caps_count_the_tenants_team_conversations(monkeypatch):
    connection = _Connection(rows=[(3,)])
    _bind(monkeypatch, connection)

    hourly = await pg_sessions.PgSessionStore().count_team_runs("acme", since=LAST)
    open_runs = await pg_sessions.PgSessionStore().count_team_runs("acme", waiting_only=True)

    (since_sql, since_params), (open_sql, open_params) = connection.calls
    assert since_sql == "SELECT count(*) FROM chat_sessions WHERE tenant = %s AND shared AND created_at >= %s"
    assert since_params == ("acme", LAST)
    assert open_sql == "SELECT count(*) FROM chat_sessions WHERE tenant = %s AND shared AND approval_waiting IS TRUE"
    assert open_params == ("acme",)
    assert hourly == open_runs == 3


async def test_the_expiry_sweep_reads_only_the_teams_unanswered_pauses_oldest_first(monkeypatch):
    columns = ("thread_id", "tenant", "principal", "domain", "title")
    connection = _Connection(rows=[("run-1", "acme", "svc-mail", "support", "support-tier1-triage · 18c2")], columns=columns)
    _bind(monkeypatch, connection)

    rows = await pg_sessions.PgSessionStore().list_expired_waiting(LAST, 50)

    ((sql, params),) = connection.calls
    assert "WHERE shared AND approval_waiting IS TRUE AND last_active_at < %s" in sql
    assert sql.endswith("ORDER BY last_active_at, thread_id LIMIT %s")
    assert params == (LAST, 50)
    assert rows[0]["thread_id"] == "run-1"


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


async def test_a_turns_end_writes_the_mark_and_the_stop_together_scoped_to_its_owner_tenant_and_domain(monkeypatch):
    """One write, so a reader never sees a run marked waiting and stopped from two different turns (RUNTIME_PATTERNS.md 163)."""
    connection = _Connection()
    _bind(monkeypatch, connection)

    await pg_sessions.PgSessionStore().set_turn_end("acme", None, "run-1", "support", waiting=False, stopped="timeout")
    await pg_sessions.PgSessionStore().set_turn_end("acme", "alice", "t1", "ecorp", waiting=False, stopped=None)

    (team_sql, team_params), (own_sql, own_params) = connection.calls
    assert team_sql == "UPDATE chat_sessions SET approval_waiting = %s, stopped = %s WHERE thread_id = %s AND tenant = %s AND domain = %s"
    assert team_params == (False, "timeout", "run-1", "acme", "support")
    assert own_sql == "UPDATE chat_sessions SET approval_waiting = %s, stopped = %s WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s"
    assert own_params == (False, None, "t1", "acme", "alice", "ecorp")
