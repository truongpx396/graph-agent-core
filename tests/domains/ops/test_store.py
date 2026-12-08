"""Tests for app/domains/ops/store.py's query construction — same "assert
the SQL text/params, no live Postgres" approach as
tests/domains/support/test_store.py / tests/domains/sales/test_store.py.
Since postgres-init/34-ops-incidents-tenant.sql the table carries a `tenant`
(docs/ACCESS_PATTERNS.md 155): every statement names it, which these tests hold
on the SQL text and params. That proves statement shape only, not what a real
Postgres returns; tests/integration/test_ops_incidents_real_postgres.py runs it.

Every function here is `async def` now (a real `AsyncConnectionPool`, see
app/platform/sql_store.py's own docstring), so every call below runs through
`asyncio.run(...)`, this repo's established pattern for exercising async
code from a plain `def test_...`.
"""
from contextlib import asynccontextmanager

from app.domains.ops import store

_INCIDENT_COLUMNS = (
    "id", "opened_by", "summary", "detail", "status", "resolution", "created_at", "resolved_at",
)


class _FakeCursor:
    def __init__(self, row=None, rows=None, rowcount=0, columns=()):
        self._row = row
        self._rows = rows or []
        self.rowcount = rowcount
        self.description = [type("Col", (), {"name": c}) for c in columns]

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return self._rows


class _FakeConnection:
    def __init__(self, row=None, rows=None, rowcount=0, columns=()):
        self.captured = {}
        self._row = row
        self._rows = rows
        self._rowcount = rowcount
        self._columns = columns

    async def execute(self, sql, params):
        self.captured["sql"] = sql
        self.captured["params"] = list(params)
        return _FakeCursor(self._row, self._rows, self._rowcount, self._columns)


def _fake_get_connection(fake):
    @asynccontextmanager
    async def get_connection():
        yield fake

    return get_connection


async def test_log_incident_returns_the_new_id(monkeypatch):
    fake = _FakeConnection(row=(1,))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    incident_id = await store.log_incident("t1", "ops-user", "latency spike", "p95 at 45s")

    assert incident_id == 1
    assert fake.captured["params"] == ["t1", "ops-user", "latency spike", "p95 at 45s", None]
    assert "INSERT INTO ops_incidents (tenant," in fake.captured["sql"]


async def test_log_incident_passes_the_tool_call_id_through(monkeypatch):
    fake = _FakeConnection(row=(1,))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.log_incident("t1", "ops-user", "latency spike", "p95 at 45s", tool_call_id="call-1")

    assert fake.captured["params"] == ["t1", "ops-user", "latency spike", "p95 at 45s", "call-1"]


async def test_log_incident_a_repeated_tool_call_id_returns_the_original_row_not_a_duplicate(
    monkeypatch,
):
    """ON CONFLICT (tool_call_id) DO NOTHING firing (no row RETURNING'd)
    falls back to reading back the existing incident's id — proves the
    exactly-once-at-the-row guarantee postgres-init/14-tool-call-id-columns.sql
    exists for, without a live Postgres."""

    class _ConflictThenSelect:
        def __init__(self):
            self.captured_sqls = []
            self.captured_params = []

        async def execute(self, sql, params):
            self.captured_sqls.append(sql)
            self.captured_params.append(list(params))
            if sql.strip().startswith("INSERT"):
                return _FakeCursor(None)  # ON CONFLICT DO NOTHING -> no RETURNING row
            return _FakeCursor((7,))  # the SELECT fallback finds the original row

    fake = _ConflictThenSelect()
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    incident_id = await store.log_incident(
        "t1", "ops-user", "latency spike", "p95 at 45s", tool_call_id="call-1"
    )

    assert incident_id == 7
    assert len(fake.captured_sqls) == 2
    assert "AND tenant = %s" in fake.captured_sqls[1] and fake.captured_params[1] == ["call-1", "t1"], "the read-back finds only this tenant's row"


async def test_list_recent_incidents_defaults_to_no_status_filter(monkeypatch):
    fake = _FakeConnection(
        rows=[(1, "ops-user", "latency spike", None, "open", None, "t", None)],
        columns=_INCIDENT_COLUMNS,
    )
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    incidents = await store.list_recent_incidents("t1")

    assert incidents[0]["summary"] == "latency spike"
    assert fake.captured["params"] == ["t1", 10]
    assert "WHERE tenant = %s" in fake.captured["sql"] and "status" not in fake.captured["sql"].split("WHERE")[1]


async def test_list_recent_incidents_filters_by_status_when_given(monkeypatch):
    fake = _FakeConnection(rows=[], columns=_INCIDENT_COLUMNS)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.list_recent_incidents("t1", limit=5, status="open")

    assert fake.captured["params"] == ["t1", "open", 5]
    assert "WHERE tenant = %s AND status = %s" in fake.captured["sql"]


async def test_resolve_incident_returns_false_when_no_row_updated(monkeypatch):
    fake = _FakeConnection(rowcount=0)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.resolve_incident("t1", 999, "fixed") is False


async def test_resolve_incident_returns_true_and_sets_resolution(monkeypatch):
    fake = _FakeConnection(rowcount=1)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.resolve_incident("t1", 1, "restarted the worker") is True
    assert fake.captured["params"] == ["restarted the worker", 1, "t1"]
    assert "WHERE id = %s AND tenant = %s" in fake.captured["sql"], "another tenant's incident number resolves nothing"
