"""The shared-conversation queries against a REAL Postgres (postgres-init/30; specs/031, docs/ACCESS_PATTERNS.md 142): what a fake connection can only echo.

`tests/adapters/outbound/postgres/test_sessions_shared_sql.py` pins the statement text; this runs it: which rows a teammate's list holds, that the tenant and the domain are
real boundaries, that a teammate's mark lands on the OWNER's row, and that the index script is safe to apply twice.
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
    for script in ("27-chat-sessions-approval-waiting.sql", "30-chat-sessions-shared-index.sql", "30-chat-sessions-shared-index.sql"):  # the container may predate them; twice is safe
        await reapply(appdata_url, script)

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg_sessions, "get_connection", get_connection)
    monkeypatch.setattr(health.sql_store, "get_connection", get_connection)
    return pg_sessions.PgSessionStore()


def fresh() -> tuple[str, dict[str, str]]:
    tenant = f"shared-{uuid.uuid4().hex}"
    return tenant, {name: f"{name}-{uuid.uuid4().hex}" for name in ("a", "b", "c", "elsewhere")}


async def test_a_teammates_list_holds_the_tenants_threads_in_that_domain_newest_first_and_no_other(store, appdata_url):
    tenant, ids = fresh()
    await store.touch(tenant, "alice", ids["a"], "first", "inbox")
    await store.touch(tenant, "bob", ids["b"], "second", "inbox")
    await store.touch(tenant, "alice", ids["elsewhere"], "other domain", "support")
    other_tenant_thread = f"foreign-{uuid.uuid4().hex}"
    await store.touch(f"{tenant}-other", "alice", other_tenant_thread, "other tenant", "inbox")

    rows = await store.list_shared(tenant, "inbox", 10)

    assert [(r["thread_id"], r["principal"]) for r in rows] == [(ids["b"], "bob"), (ids["a"], "alice")], "the whole tenant's, in that domain, the most recently active first"
    assert [r["thread_id"] for r in await store.list_shared(tenant, "inbox", 1)] == [ids["b"]], "and the limit is the database's"
    assert await store.list_shared(tenant, "ecorp", 10) == []


async def test_find_says_who_owns_a_thread_only_for_the_right_tenant_and_domain(store):
    tenant, ids = fresh()
    await store.touch(tenant, "alice", ids["a"], "t", "inbox")

    assert await store.find(tenant, ids["a"], "inbox") == "alice"
    assert await store.find(tenant, ids["a"], "support") is None, "the same id under another domain is not found"
    assert await store.find(f"{tenant}-other", ids["a"], "inbox") is None, "and another tenant's lookup finds nothing"
    assert await store.find(tenant, "no-such-thread", "inbox") is None


async def test_a_teammates_mark_lands_on_the_owners_row_and_only_in_the_domain_and_tenant_named(store):
    tenant, ids = fresh()
    await store.touch(tenant, "alice", ids["a"], "t", "inbox")
    await store.touch(tenant, "alice", ids["b"], "t", "support")

    await store.set_approval_waiting(tenant, None, ids["a"], "inbox", waiting=True)  # a teammate's turn paused: no principal, the owner's row
    await store.set_approval_waiting(tenant, None, ids["b"], "inbox", waiting=True)  # the wrong domain for that thread
    await store.set_approval_waiting(f"{tenant}-other", None, ids["a"], "inbox", waiting=False)  # the wrong tenant

    waiting = await store.list_waiting_shared(tenant, ["inbox"], 10)
    assert [(r["thread_id"], r["principal"], r["checked"]) for r in waiting] == [(ids["a"], "alice", True)]
    assert [r["thread_id"] for r in await store.list_waiting(tenant, "alice", "support", 10)] == [ids["b"]], "the support thread was never recorded, so it is only 'maybe waiting'"
    assert [r["checked"] for r in await store.list_waiting(tenant, "alice", "support", 10)] == [False]


async def test_the_teams_waiting_list_is_the_marked_first_then_the_never_recorded_and_not_the_cleared(store):
    tenant, ids = fresh()
    for name in ("a", "b", "c"):  # oldest first
        await store.touch(tenant, "alice", ids[name], "t", "inbox")
    await store.set_approval_waiting(tenant, None, ids["a"], "inbox", waiting=True)
    await store.set_approval_waiting(tenant, None, ids["c"], "inbox", waiting=False)

    rows = await store.list_waiting_shared(tenant, ["inbox"], 10)

    assert [(r["thread_id"], r["checked"]) for r in rows] == [(ids["a"], True), (ids["b"], False)]
    assert await store.list_waiting_shared(tenant, ["support"], 10) == []
    assert await store.list_waiting_shared(tenant, [], 10) == [], "no domain named is nothing, not everything"


async def test_the_index_script_made_the_index_the_lists_read_by(store, appdata_url):
    async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
        cur = await conn.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'chat_sessions' AND indexname = 'chat_sessions_tenant_domain_idx'")
        row = await cur.fetchone()

    assert row is not None and "tenant, domain, last_active_at DESC" in row[0]
