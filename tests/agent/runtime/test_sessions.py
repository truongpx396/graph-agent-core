"""Tests for app/agent/runtime/sessions.py — the session directory backing item #9's
web UI switcher. Same "assert the query text/params, not a live query
result" approach tests/platform/test_sql_store.py already uses, extended with
fetchone() (session_belongs_to's single-row lookup) alongside
fetchall() (list_sessions).

`upsert_session`/`list_sessions`/`session_belongs_to`/`get_connection` are
all `async def`/`@asynccontextmanager` now (a real `AsyncConnectionPool`,
see app/platform/sql_store.py's own docstring), so every call below runs
through `asyncio.run(...)`, this repo's established pattern for exercising
async code from a plain `def test_...`.
"""
from contextlib import asynccontextmanager

from app.adapters.outbound.postgres import sessions as pg_sessions
from app.agent.runtime import sessions

TEST_CTX = {"tenant": "ecorp", "principal": "p1", "claims": {}}


class _FakeCursor:
    def __init__(self, rows, columns, one=None):
        self._rows = rows
        self._one = one
        self.description = [type("Col", (), {"name": c}) for c in columns]

    async def fetchall(self):
        return self._rows

    async def fetchone(self):
        return self._one


_LISTED = ("thread_id", "title", "created_at", "last_active_at", "labels", "waiting", "stopped")


class _FakeConnection:
    """`async with get_connection() as conn: await conn.execute(sql, params)`
    — mirrors psycopg3's AsyncConnection, which exposes `.execute()`
    directly (no separate `.cursor()` call needed)."""

    def __init__(self, rows=(), columns=("thread_id", "title", "created_at", "last_active_at"), one=None):
        self.captured = {}
        self._rows = rows
        self._columns = columns
        self._one = one

    async def execute(self, sql, params):
        self.captured["sql"] = sql
        self.captured["params"] = list(params)
        return _FakeCursor(self._rows, self._columns, self._one)


def _fake_get_connection(fake):
    @asynccontextmanager
    async def get_connection():
        yield fake

    return get_connection


class TestUpsertSession:
    async def test_writes_thread_tenant_principal_and_title(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(TEST_CTX, "t1", "What is the refund policy?")

        assert "INSERT INTO chat_sessions" in fake.captured["sql"]
        assert "ON CONFLICT (thread_id)" in fake.captured["sql"]
        assert fake.captured["params"] == ["t1", "ecorp", "p1", "What is the refund policy?", "ecorp"]

    async def test_writes_a_non_default_domain_too(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(TEST_CTX, "t1", "where is my order?", domain="support")

        assert fake.captured["params"][-1] == "support"

    async def test_on_conflict_never_touches_title_or_domain_only_last_active_at(self, monkeypatch):
        """The whole point: a session's displayed title AND domain stay
        whatever its FIRST turn actually was, later turns only refresh
        last_active_at (see this module's own docstring on why a domain
        can't be silently reassigned by a later turn)."""
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(TEST_CTX, "t1", "second turn's text")

        sql = fake.captured["sql"]
        conflict_clause = sql.split("ON CONFLICT (thread_id)")[1]
        assert "title" not in conflict_clause
        assert "domain" not in conflict_clause
        assert "last_active_at" in conflict_clause

    async def test_long_title_is_truncated_with_an_ellipsis(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))
        long_text = "x" * 200

        await sessions.upsert_session(TEST_CTX, "t1", long_text)

        title = fake.captured["params"][3]
        assert len(title) == sessions.TITLE_MAX_CHARS + 1  # +1 for the trailing "…"
        assert title.endswith("…")

    async def test_blank_title_falls_back_to_a_default(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(TEST_CTX, "t1", "   ")

        assert fake.captured["params"][3] == "New conversation"

    async def test_invalid_ctx_never_queries(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(None, "t1", "hello")
        await sessions.upsert_session({"tenant": "", "principal": "", "claims": {}}, "t1", "hello")

        assert fake.captured == {}

    async def test_missing_thread_id_never_queries(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.upsert_session(TEST_CTX, "", "hello")

        assert fake.captured == {}

    async def test_a_db_failure_never_raises(self, monkeypatch):
        @asynccontextmanager
        async def _raising_get_connection():
            raise RuntimeError("connection refused")
            yield  # pragma: no cover - unreachable, makes this a generator

        monkeypatch.setattr(pg_sessions, "get_connection", _raising_get_connection)

        await sessions.upsert_session(TEST_CTX, "t1", "hello")  # must not raise


class TestListSessions:
    async def test_scopes_to_tenant_principal_and_domain(self, monkeypatch):
        fake = _FakeConnection(rows=[])
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.list_sessions(TEST_CTX)

        assert "WHERE tenant = %s AND principal = %s AND domain = %s" in fake.captured["sql"]
        assert fake.captured["params"] == ["ecorp", "p1", "ecorp"]

    async def test_a_different_domain_is_a_different_scope(self, monkeypatch):
        fake = _FakeConnection(rows=[])
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.list_sessions(TEST_CTX, domain="support")

        assert fake.captured["params"] == ["ecorp", "p1", "support"]

    async def test_every_domain_is_still_one_tenant_and_one_person(self, monkeypatch):
        fake = _FakeConnection(rows=[])
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.list_sessions(TEST_CTX, domain=None)

        assert "WHERE tenant = %s AND principal = %s ORDER BY" in fake.captured["sql"] and "domain, labels" in fake.captured["sql"]
        assert fake.captured["params"] == ["ecorp", "p1"]

    async def test_orders_most_recently_active_first(self, monkeypatch):
        fake = _FakeConnection(rows=[])
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.list_sessions(TEST_CTX)

        assert "ORDER BY last_active_at DESC" in fake.captured["sql"]

    async def test_returns_dicts_not_raw_tuples(self, monkeypatch):
        fake = _FakeConnection(
            rows=[("t1", "Refund question", "2026-01-01", "2026-01-02", [], False, None)], columns=_LISTED,
        )
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        result = await sessions.list_sessions(TEST_CTX)

        assert result == [
            {
                "thread_id": "t1",
                "title": "Refund question",
                "created_at": "2026-01-01",
                "last_active_at": "2026-01-02",
                "labels": [],
                "waiting": False,
                "stopped": None,
                "system_run": False,
            }
        ]

    async def test_a_system_run_says_so_with_its_labels_and_whether_it_waits(self, monkeypatch):
        """The web client lists the runs a pipeline started apart from a person's own and tags them (specs/034, Part 4): what tells them apart is the id only the
        system-run route derives, and the labels the run was started with."""
        fake = _FakeConnection(rows=[("sysrun:abc", "support-tier1-triage · m1", "2026-01-01", "2026-01-02", ["urgent", "suspected_attack"], True, None)], columns=_LISTED)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        [row] = await sessions.list_sessions(TEST_CTX)

        assert (row["system_run"], row["labels"], row["waiting"]) == (True, ["urgent", "suspected_attack"], True)

    async def test_a_row_from_before_the_labels_column_reads_as_no_labels(self, monkeypatch):
        fake = _FakeConnection(rows=[("t1", "x", "2026-01-01", "2026-01-02", None, None, None)], columns=_LISTED)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        [row] = await sessions.list_sessions(TEST_CTX)

        assert (row["system_run"], row["labels"], row["waiting"], row["stopped"]) == (False, [], False, None)

    async def test_a_run_that_stopped_says_why(self, monkeypatch):
        """RUNTIME_PATTERNS.md 163: the list is how the team sees a run that timed out, since nobody watched its stream."""
        fake = _FakeConnection(rows=[("sysrun:abc", "support-tier1-triage · m1", "2026-01-01", "2026-01-02", [], False, "timeout")], columns=_LISTED)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        [row] = await sessions.list_sessions(TEST_CTX)

        assert (row["system_run"], row["waiting"], row["stopped"]) == (True, False, "timeout")
        assert ", stopped FROM chat_sessions" in fake.captured["sql"]

    async def test_invalid_ctx_returns_empty_without_querying(self, monkeypatch):
        fake = _FakeConnection(rows=[("t1", "x", "y", "z")])
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.list_sessions(None) == []
        assert fake.captured == {}


class TestSessionBelongsTo:
    async def test_true_when_a_matching_row_exists(self, monkeypatch):
        fake = _FakeConnection(one=(1,))
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.session_belongs_to(TEST_CTX, "t1") is True
        assert fake.captured["params"] == ["t1", "ecorp", "p1", "ecorp"]

    async def test_domain_is_always_passed_as_a_query_param_not_checked_after_the_fact(self, monkeypatch):
        """Same "prove the query is ALWAYS parameterized" spirit as
        test_a_different_tenant_or_principal_cannot_claim_ownership below — a live-DB integration concern, not
        provable against this fake (which returns its canned `one` regardless of params).
        """
        fake = _FakeConnection(one=(1,))
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.session_belongs_to(TEST_CTX, "t1", domain="sales")

        assert fake.captured["params"] == ["t1", "ecorp", "p1", "sales"]

    async def test_false_when_no_matching_row(self, monkeypatch):
        fake = _FakeConnection(one=None)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.session_belongs_to(TEST_CTX, "t1") is False

    async def test_false_for_invalid_ctx_without_querying(self, monkeypatch):
        fake = _FakeConnection(one=(1,))
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.session_belongs_to(None, "t1") is False
        assert fake.captured == {}

    async def test_a_different_tenant_or_principal_cannot_claim_ownership(self, monkeypatch):
        """This test doesn't prove the SQL itself is correctly scoped (a
        live-DB integration concern) — it proves the query is ALWAYS
        parameterized with ctx's own tenant/principal, never anything
        else, so a caller can't widen the check by any means available
        through this function's own interface."""
        fake = _FakeConnection(one=None)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        other_ctx = {"tenant": "other-co", "principal": "p9", "claims": {}}
        await sessions.session_belongs_to(other_ctx, "t1")

        assert fake.captured["params"] == ["t1", "other-co", "p9", "ecorp"]


class _RecordingConnection:
    """Records EVERY statement, unlike `_FakeConnection` (last one only) —
    `claim_session` is an INSERT followed by a SELECT and the pair is the
    contract."""

    def __init__(self, owned=True):
        self.statements: list[tuple[str, list]] = []
        self._owned = owned

    async def execute(self, sql, params):
        self.statements.append((sql, list(params)))
        return _FakeCursor([], ("x",), one=(1,) if self._owned else None)


class TestClaimSession:
    """The ownership gate for `POST /chat/stream/queued` (conversation ownership, constitution Principle I)."""

    async def test_inserts_only_if_absent_then_checks_the_caller_owns_the_row(self, monkeypatch):
        fake = _RecordingConnection(owned=True)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.claim_session(TEST_CTX, "t1", "hello there", domain="sales") is True

        (insert_sql, insert_params), (select_sql, select_params) = fake.statements
        assert "INSERT INTO chat_sessions" in insert_sql
        assert "ON CONFLICT (thread_id) DO NOTHING" in insert_sql
        assert "DO UPDATE" not in insert_sql, "a claim must never touch an existing row"
        assert insert_params == ["t1", "ecorp", "p1", "hello there", "sales"]
        assert "tenant = %s" in select_sql and "principal = %s" in select_sql and "domain = %s" in select_sql
        assert select_params == ["t1", "ecorp", "p1", "sales"]

    async def test_false_when_the_row_belongs_to_someone_else(self, monkeypatch):
        fake = _RecordingConnection(owned=False)
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.claim_session(TEST_CTX, "t1", "hello") is False

    async def test_title_is_trimmed_and_defaulted_like_upsert_session(self, monkeypatch):
        fake = _RecordingConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.claim_session(TEST_CTX, "t1", "x" * 200)
        await sessions.claim_session(TEST_CTX, "t2", "   ")

        assert fake.statements[0][1][3] == "x" * sessions.TITLE_MAX_CHARS + "…"
        assert fake.statements[2][1][3] == "New conversation"

    async def test_false_for_an_invalid_ctx_or_empty_thread_without_querying(self, monkeypatch):
        fake = _RecordingConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        assert await sessions.claim_session(None, "t1", "hi") is False
        assert await sessions.claim_session({"tenant": "", "principal": "", "claims": {}}, "t1", "hi") is False
        assert await sessions.claim_session(TEST_CTX, "", "hi") is False
        assert fake.statements == []

    async def test_a_store_failure_propagates_instead_of_granting_access(self, monkeypatch):
        """Unlike `upsert_session` (best-effort bookkeeping that must not fail
        a turn), this is an AUTHORIZATION decision: when it cannot be made
        the answer is "no", not "probably fine"."""
        import pytest

        @asynccontextmanager
        async def broken_connection():
            raise ConnectionError("appdata is down")
            yield  # pragma: no cover

        monkeypatch.setattr(pg_sessions, "get_connection", broken_connection)

        with pytest.raises(ConnectionError):
            await sessions.claim_session(TEST_CTX, "t1", "hi")


class TestApprovalMark:
    """The statements behind `GET /chat/approvals` (RUNTIME_PATTERNS.md 123). The ordering and the NULL handling are held against a real Postgres
    (tests/integration/test_approval_mark_real_postgres.py)."""

    async def test_a_mark_is_written_only_to_the_callers_own_row_in_that_domain(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.mark_approval_waiting(TEST_CTX, "t1", waiting=True, domain="support")

        assert "WHERE thread_id = %s AND tenant = %s AND principal = %s AND domain = %s" in fake.captured["sql"]
        assert "IS NULL" not in fake.captured["sql"]
        assert fake.captured["params"] == [True, "t1", "ecorp", "p1", "support"]

    async def test_a_reader_writes_only_where_nothing_was_recorded(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.mark_approval_waiting(TEST_CTX, "t1", waiting=False, only_unchecked=True)

        assert fake.captured["sql"].endswith("AND approval_waiting IS NULL")

    async def test_no_identity_or_no_thread_writes_nothing(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.mark_approval_waiting(None, "t1", waiting=True)
        await sessions.mark_approval_waiting(TEST_CTX, "", waiting=True)

        assert fake.captured == {}

    async def test_the_list_is_scoped_to_the_caller_and_bounded(self, monkeypatch):
        fake = _FakeConnection()
        monkeypatch.setattr(pg_sessions, "get_connection", _fake_get_connection(fake))

        await sessions.waiting_sessions(TEST_CTX, "support", 50)
        assert "tenant = %s AND principal = %s AND approval_waiting IS NOT FALSE AND domain = %s" in fake.captured["sql"]
        assert fake.captured["params"] == ["ecorp", "p1", "support", 50]

        await sessions.waiting_sessions(TEST_CTX, None, 50)
        assert "domain = %s" not in fake.captured["sql"] and fake.captured["params"] == ["ecorp", "p1", 50]

        assert await sessions.waiting_sessions(None, None, 50) == []
