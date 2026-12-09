"""Tests for app/domains/support/store.py's query construction — same
"assert the SQL text/params, no live Postgres" approach as
tests/platform/test_sql_store.py.

Every function here is `async def` now (a real `AsyncConnectionPool`, see
app/platform/sql_store.py's own docstring), so every call below runs through
`asyncio.run(...)`, this repo's established pattern for exercising async
code from a plain `def test_...`.
"""
from contextlib import asynccontextmanager

import pytest

from app.domains.support import store


class _FakeCursor:
    def __init__(self, row=None, rows=None, rowcount=0, columns=None):
        self._row = row
        self._rows = rows or []
        self.rowcount = rowcount
        self.description = [
            type("Col", (), {"name": c})
            for c in (
                columns
                or (
                    "id", "tenant", "requester", "subject", "description", "priority",
                    "status", "escalation_reason", "created_at", "updated_at", "notes",
                )
            )
        ]

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return self._rows


class _FakeConnection:
    def __init__(self, row=None, rows=None, rowcount=0, columns=None):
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


async def test_create_ticket_always_scopes_to_tenant_and_returns_the_new_id(monkeypatch):
    fake = _FakeConnection(row=(42,))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    ticket_id = await store.create_ticket("ecorp", "alice", "Login broken", "Can't log in", "high")

    assert ticket_id == 42
    assert "tenant" in fake.captured["sql"]
    assert fake.captured["params"][0] == "ecorp"
    assert fake.captured["params"][-1] is None  # tool_call_id defaults to None


async def test_create_ticket_passes_the_tool_call_id_through(monkeypatch):
    fake = _FakeConnection(row=(42,))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.create_ticket(
        "ecorp", "alice", "Login broken", "Can't log in", "high", tool_call_id="call-1"
    )

    assert fake.captured["params"][-1] == "call-1"


async def test_create_ticket_a_repeated_tool_call_id_returns_the_original_row_not_a_duplicate(
    monkeypatch,
):
    """ON CONFLICT (tool_call_id) DO NOTHING firing (no row RETURNING'd)
    falls back to reading back the existing ticket's id — proves the
    exactly-once-at-the-row guarantee postgres-init/14-tool-call-id-columns.sql
    exists for, without a live Postgres."""

    class _ConflictThenSelect:
        def __init__(self):
            self.captured_sqls = []

        async def execute(self, sql, params):
            self.captured_sqls.append(sql)
            if sql.strip().startswith("INSERT"):
                return _FakeCursor(None)
            return _FakeCursor((9,))

    fake = _ConflictThenSelect()
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    ticket_id = await store.create_ticket(
        "ecorp", "alice", "Login broken", "Can't log in", "high", tool_call_id="call-1"
    )

    assert ticket_id == 9
    assert len(fake.captured_sqls) == 2


@pytest.mark.parametrize("reason, status", [(None, "open"), ("needs a refund", "escalated")])
async def test_create_ticket_inserts_it_already_escalated_when_it_has_a_reason(monkeypatch, reason, status):
    """One statement for both (TOOL_PATTERNS.md 110): a second UPDATE could fail, or name the wrong ticket, and leave it open."""
    fake = _FakeConnection(row=(42,))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.create_ticket("ecorp", "alice", "Refund", "Order twice", "normal", tool_call_id="call-1", escalation_reason=reason)

    assert fake.captured["sql"].startswith("INSERT")
    assert fake.captured["params"] == ["ecorp", "alice", "Refund", "Order twice", "normal", status, reason, "call-1"]


async def test_get_ticket_scopes_to_tenant_and_id(monkeypatch):
    fake = _FakeConnection(
        row=(1, "ecorp", "alice", "s", "d", "normal", "open", None, "t", "t", "first\nsecond")
    )
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    ticket = await store.get_ticket("ecorp", 1, requester=None)

    assert ticket["id"] == 1
    # notes now comes back from STRING_AGG over support_ticket_comments
    # (postgres-init/15-append-notes-as-rows.sql), not a stored column —
    # this proves the dict key still comes through unchanged either way.
    assert ticket["notes"] == "first\nsecond"
    assert fake.captured["params"] == ["ecorp", 1]
    assert "support_ticket_comments" in fake.captured["sql"]
    assert "GROUP BY" in fake.captured["sql"]


async def test_get_ticket_returns_none_for_no_match(monkeypatch):
    fake = _FakeConnection(row=None)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.get_ticket("ecorp", 999, requester=None) is None


async def test_escalate_ticket_returns_false_when_no_row_updated(monkeypatch):
    fake = _FakeConnection(rowcount=0)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.escalate_ticket("ecorp", 999, "reason", requester=None) is False


async def test_escalate_ticket_returns_true_and_scopes_to_tenant(monkeypatch):
    fake = _FakeConnection(rowcount=1)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.escalate_ticket("ecorp", 1, "billing issue", requester=None) is True
    assert fake.captured["params"] == ["billing issue", "ecorp", 1]


# A ticket number is a reference the model passes: for a customer every statement that takes one also names the requester (pattern 170).
async def test_a_customers_get_ticket_also_filters_on_the_requester(monkeypatch):
    fake = _FakeConnection(row=None)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.get_ticket("ecorp", 5, requester="cust-1") is None
    assert "t.requester = %s" in fake.captured["sql"]
    assert fake.captured["params"] == ["ecorp", 5, "cust-1"]


async def test_the_teams_get_ticket_has_no_requester_predicate(monkeypatch):
    fake = _FakeConnection(row=None)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.get_ticket("ecorp", 5, requester=None)

    assert "requester" not in fake.captured["sql"].split("WHERE")[1]
    assert fake.captured["params"] == ["ecorp", 5]


async def test_a_customers_escalation_only_updates_their_own_ticket(monkeypatch):
    fake = _FakeConnection(rowcount=0)
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.escalate_ticket("ecorp", 5, "refund", requester="cust-1") is False
    assert fake.captured["sql"].endswith("WHERE tenant = %s AND id = %s AND requester = %s")
    assert fake.captured["params"] == ["refund", "ecorp", 5, "cust-1"]


async def test_a_customers_comment_finds_only_their_own_ticket_and_never_reaches_the_insert(monkeypatch):
    fake = _SequencedConnection(rows=[None])  # the ownership check finds nothing: the ticket is someone else's
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.add_comment("ecorp", 5, "me too", requester="cust-1") is False
    assert "AND requester = %s" in fake.captured_sqls[0]
    assert fake.captured_params[0] == ["ecorp", 5, "cust-1"]
    assert len(fake.captured_sqls) == 1


def test_a_caller_cannot_leave_the_requester_out_by_forgetting_it():
    """No default on purpose: a new caller must say `None` (the team) out loud, so an unscoped read is never the thing that happens by omission."""
    import inspect

    for fn in (store.get_ticket, store.escalate_ticket, store.add_comment):
        param = inspect.signature(fn).parameters["requester"]
        assert param.default is inspect.Parameter.empty and param.kind is inspect.Parameter.KEYWORD_ONLY


async def test_list_tickets_for_requester_scopes_to_tenant_and_requester(monkeypatch):
    fake = _FakeConnection(
        rows=[(1, "Login broken", "high", "open", "t")],
        columns=("id", "subject", "priority", "status", "created_at"),
    )
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    tickets = await store.list_tickets_for_requester("ecorp", "alice")

    assert tickets[0]["subject"] == "Login broken"
    assert fake.captured["params"][:2] == ["ecorp", "alice"]


async def test_list_tickets_for_requester_respects_the_limit_param(monkeypatch):
    fake = _FakeConnection(rows=[], columns=("id", "subject", "priority", "status", "created_at"))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.list_tickets_for_requester("ecorp", "alice", limit=3)

    assert fake.captured["params"] == ["ecorp", "alice", 3]


class _SequencedConnection:
    """Returns one fixed row per call, in order — add_comment issues up to
    three statements (ticket-exists check, insert, updated_at bump), each
    needing its own canned response, unlike the single-query functions
    `_FakeConnection` above already covers."""

    def __init__(self, rows):
        self._rows = list(rows)
        self.captured_sqls = []
        self.captured_params = []

    async def execute(self, sql, params):
        self.captured_sqls.append(sql)
        self.captured_params.append(list(params))
        return _FakeCursor(self._rows.pop(0) if self._rows else None)


async def test_add_comment_returns_false_when_no_ticket_exists(monkeypatch):
    fake = _SequencedConnection(rows=[None])  # the existence check finds nothing
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.add_comment("ecorp", 999, "still broken", requester=None) is False
    assert len(fake.captured_sqls) == 1  # never reached the INSERT


async def test_add_comment_inserts_a_comment_row_scoped_to_tenant(monkeypatch):
    fake = _SequencedConnection(rows=[(1,), None, None])  # exists, insert, updated_at bump
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    assert await store.add_comment("ecorp", 1, "still broken", requester=None) is True
    insert_sql, insert_params = fake.captured_sqls[1], fake.captured_params[1]
    assert "INSERT INTO support_ticket_comments" in insert_sql
    assert "ON CONFLICT (tool_call_id) DO NOTHING" in insert_sql
    assert insert_params == ["ecorp", 1, "still broken", None]


async def test_add_comment_passes_the_tool_call_id_through(monkeypatch):
    fake = _SequencedConnection(rows=[(1,), None, None])
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    await store.add_comment("ecorp", 1, "still broken", tool_call_id="call-1", requester=None)

    assert fake.captured_params[1] == ["ecorp", 1, "still broken", "call-1"]


async def test_add_comment_a_repeated_tool_call_id_is_a_no_op_not_a_duplicate(monkeypatch):
    """The actual fix: ON CONFLICT DO NOTHING means a genuine replay under
    the same tool_call_id never produces a second comment row — unlike
    the old column-append version, which doubled the text every time."""
    fake = _SequencedConnection(rows=[(1,), None, None])
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    result = await store.add_comment("ecorp", 1, "still broken", tool_call_id="call-1", requester=None)

    assert result is True  # still reports success — the comment IS recorded, just not twice
    assert len(fake.captured_sqls) == 3  # exists-check, insert (no-ops), updated_at bump — never a second insert


async def test_list_team_tickets_scopes_to_the_tenant_only_and_is_newest_first_and_bounded(monkeypatch):
    fake = _FakeConnection(rows=[(2, "Checkout fails", "high", "open", "t")], columns=("id", "subject", "priority", "status", "created_at"))
    monkeypatch.setattr(store, "get_connection", _fake_get_connection(fake))

    tickets = await store.list_team_tickets("ecorp", limit=7)

    assert tickets[0]["subject"] == "Checkout fails"
    assert fake.captured["params"] == ["ecorp", 7]  # no requester: that is the point of the team's view
    sql = fake.captured.get("sql", "")
    assert "tenant = %s" in sql and "ORDER BY created_at DESC" in sql
