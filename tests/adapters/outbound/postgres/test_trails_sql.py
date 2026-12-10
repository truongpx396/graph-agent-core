"""The statements `PgAnswerTrailStore` runs (CHANNEL_PATTERNS.md 167): every one names the tenant, and the open turn is the row whose answer id is ''. Fake cursors:
this proves the statements' shape, not what a real primary key does with them."""
from contextlib import asynccontextmanager

import pytest

from app.adapters.outbound.postgres import trails as pg_trails

TRAIL = {"steps": [], "worked_ms": 5, "usage": None}


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


@pytest.fixture
def connection(monkeypatch):
    class _Connection:
        def __init__(self):
            self.calls = []
            self.rows = []

        async def execute(self, sql, params=()):
            self.calls.append((" ".join(sql.split()), tuple(params)))
            return _Cursor(self.rows)

    conn = _Connection()

    @asynccontextmanager
    async def get_connection():
        yield conn

    monkeypatch.setattr(pg_trails, "get_connection", get_connection)
    return conn


async def test_an_answers_trail_is_an_upsert_keyed_by_tenant_thread_and_answer(connection):
    await pg_trails.PgAnswerTrailStore().keep("acme", "t1", "a1", TRAIL)

    ((sql, params),) = connection.calls
    assert "ON CONFLICT (tenant, thread_id, message_id) DO UPDATE" in sql
    assert params[:3] == ("acme", "t1", "a1") and params[3].obj == TRAIL


async def test_the_open_turn_is_taken_once_and_never_read_as_an_answer(connection):
    connection.rows = [(TRAIL,)]
    store = pg_trails.PgAnswerTrailStore()

    assert await store.take_open("acme", "t1") == TRAIL
    await store.keep_open("acme", "t1", TRAIL)
    connection.rows = [("a1", TRAIL)]
    assert await store.trails("acme", "t1") == {"a1": TRAIL}

    (take, take_params), (keep, keep_params), (read, read_params) = connection.calls
    assert take.startswith("DELETE FROM answer_trails") and "RETURNING trail" in take and take_params == ("acme", "t1", "")
    assert keep_params[:3] == ("acme", "t1", "")
    assert "message_id <> %s" in read and read_params == ("acme", "t1", "")


async def test_deleting_a_conversations_trails_is_scoped_to_its_tenant(connection):
    await pg_trails.PgAnswerTrailStore().delete_thread("acme", "t1")

    ((sql, params),) = connection.calls
    assert sql == "DELETE FROM answer_trails WHERE tenant = %s AND thread_id = %s" and params == ("acme", "t1")


async def test_looking_at_the_open_turn_reads_it_and_removes_nothing(connection):
    connection.rows = [(TRAIL,)]

    assert await pg_trails.PgAnswerTrailStore().peek_open("acme", "t1") == TRAIL

    ((sql, params),) = connection.calls
    assert sql.startswith("SELECT trail FROM answer_trails") and "DELETE" not in sql
    assert "tenant = %s" in sql and params == ("acme", "t1", "")
