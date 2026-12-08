"""The may-be-waiting mark against a REAL Postgres (postgres-init/27; RUNTIME_PATTERNS.md 123): what a fake connection can only echo.

Which rows `IS NOT FALSE` keeps, the order `DESC NULLS LAST` gives, that a new row has no mark, and that a reader's write skips a marked row.
Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest

from app.adapters.inbound.api import health
from app.adapters.outbound.postgres import sessions as pg_sessions
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop, which an async one could not


@pytest.fixture
async def store(monkeypatch, appdata_url):
    await reapply(appdata_url, "27-chat-sessions-approval-waiting.sql")  # the shared container may predate the script
    await reapply(appdata_url, "27-chat-sessions-approval-waiting.sql")  # applying it twice is safe
    await reapply(appdata_url, "37-chat-sessions-stopped.sql")

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg_sessions, "get_connection", get_connection)
    monkeypatch.setattr(health.sql_store, "get_connection", get_connection)
    return pg_sessions.PgSessionStore()


async def test_the_marked_come_first_the_never_recorded_next_and_the_idle_not_at_all(store):
    tenant = f"mark-{uuid.uuid4().hex}"
    ids = {name: f"{name}-{uuid.uuid4().hex}" for name in ("marked", "unrecorded", "idle")}
    for name in ids:  # oldest first, so the marked one is the least recently active
        await store.touch(tenant, "alice", ids[name], "t", "ecorp")
    await store.set_approval_waiting(tenant, "alice", ids["marked"], "ecorp", waiting=True)
    await store.set_approval_waiting(tenant, "alice", ids["idle"], "ecorp", waiting=False)

    rows = await store.list_waiting(tenant, "alice", None, 10)

    assert [(r["thread_id"], r["checked"], r["domain"]) for r in rows] == [(ids["marked"], True, "ecorp"), (ids["unrecorded"], False, "ecorp")]
    assert [r["thread_id"] for r in await store.list_waiting(tenant, "alice", "ecorp", 1)] == [ids["marked"]]
    assert await store.list_waiting(tenant, "alice", "support", 10) == []


async def test_a_readers_write_skips_a_recorded_row_and_another_callers_write_skips_the_row(store):
    tenant, thread = f"mark-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    await store.touch(tenant, "alice", thread, "t", "ecorp")

    await store.set_approval_waiting(tenant, "bob", thread, "ecorp", waiting=False)
    await store.set_approval_waiting("another-tenant", "alice", thread, "ecorp", waiting=False)
    await store.set_approval_waiting(tenant, "alice", thread, "support", waiting=False)
    assert [r["checked"] for r in await store.list_waiting(tenant, "alice", None, 10)] == [False], "nobody else's write touched it"

    await store.set_approval_waiting(tenant, "alice", thread, "ecorp", waiting=True)
    await store.set_approval_waiting(tenant, "alice", thread, "ecorp", waiting=False, only_unchecked=True)

    assert [(r["thread_id"], r["checked"]) for r in await store.list_waiting(tenant, "alice", None, 10)] == [(thread, True)]


async def test_a_turns_stop_is_listed_with_the_row_and_the_next_end_clears_it(store):
    """RUNTIME_PATTERNS.md 163: the column the list reads, written in the same statement as the mark."""
    tenant, thread = f"stop-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    await store.touch(tenant, "alice", thread, "t", "ecorp")

    await store.set_turn_end(tenant, "alice", thread, "ecorp", waiting=False, stopped="timeout")
    assert [(r["thread_id"], r["stopped"], r["waiting"]) for r in await store.list(tenant, "alice", "ecorp")] == [(thread, "timeout", False)]

    await store.set_turn_end(tenant, None, thread, "ecorp", waiting=True, stopped=None)
    assert [(r["stopped"], r["waiting"]) for r in await store.list(tenant, "alice", None)] == [(None, True)]


async def test_readiness_finds_a_column_the_database_lacks_and_not_one_it_has(store, monkeypatch):
    assert not [w for w in await health._appdata_schema_warnings() if "column" in w]

    monkeypatch.setattr(health, "APPDATA_COLUMNS", (("chat_sessions", "no_such_column", "99-x.sql"), ("no_such_table", "c", "98-y.sql")))

    (warning,) = [w for w in await health._appdata_schema_warnings() if "column" in w]
    assert "chat_sessions.no_such_column" in warning and "no_such_table" not in warning, "a missing table is the table warning's to report"
