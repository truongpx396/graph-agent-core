"""The shared-conversation queries against a REAL Postgres (postgres-init/30 and 31; specs/031, specs/032, docs/ACCESS_PATTERNS.md 142 to 145): what a fake connection can only echo.

`tests/adapters/outbound/postgres/test_sessions_shared_sql.py` pins the statement text; this runs it: which rows a teammate's list holds, that the tenant and the domain are
real boundaries, that a teammate's mark lands on the OWNER's row, that the team's flag is written once at creation and never changed, what the caps count, and what the expiry sweep reads;
and that the index script is safe to apply twice.
Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from app.adapters.inbound.api import health
from app.adapters.outbound.postgres import sessions as pg_sessions
from app.ports.outbound.sessions import SessionRef
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop, which an async one could not


@pytest.fixture
async def store(monkeypatch, appdata_url):
    for script in (
        "27-chat-sessions-approval-waiting.sql", "30-chat-sessions-shared-index.sql", "31-chat-sessions-shared-flag.sql", "31-chat-sessions-shared-flag.sql",
    ):  # the container may predate them; twice is safe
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

    assert await store.find(tenant, ids["a"], "inbox") == SessionRef(principal="alice", shared=False, title="t")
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


# --- the team's own conversations (postgres-init/31; specs/032) -----------------------------------------------------------------------------------------


async def test_a_conversation_is_the_teams_only_if_it_was_created_so_and_never_becomes_so_later(store):
    tenant, ids = fresh()

    assert await store.claim(tenant, "svc-mail", ids["a"], "triage · 18c2", "support", shared=True)
    assert await store.claim(tenant, "alice", ids["b"], "my chat", "support")
    assert await store.claim(tenant, "alice", ids["b"], "my chat", "support", shared=True), "a second claim of her own id reports ownership"
    await store.touch(tenant, "svc-mail", ids["b"], "t", "support")  # the per-turn write-through is `ON CONFLICT DO UPDATE`: it must not touch the flag either

    assert await store.find(tenant, ids["a"], "support") == SessionRef(principal="svc-mail", shared=True, title="triage · 18c2")
    assert await store.find(tenant, ids["b"], "support") == SessionRef(principal="alice", shared=False, title="my chat"), "the flag is written on the creating insert only"
    assert not await store.claim(tenant, "mallory", ids["a"], "t", "support", shared=True), "and an id someone else owns stays theirs"


async def test_a_domain_shared_only_for_runs_lists_only_the_conversations_they_created(store):
    tenant, ids = fresh()
    await store.claim(tenant, "svc-mail", ids["a"], "run", "support", shared=True)
    await store.claim(tenant, "alice", ids["b"], "private", "support")

    flagged = await store.list_shared(tenant, "support", 10, flagged_only=True)
    everything = await store.list_shared(tenant, "support", 10)

    assert [r["thread_id"] for r in flagged] == [ids["a"]]
    assert sorted(r["thread_id"] for r in everything) == sorted([ids["a"], ids["b"]])


async def test_the_waiting_list_takes_whole_domains_and_only_the_flagged_ones_of_the_others(store):
    tenant, ids = fresh()
    await store.claim(tenant, "svc-mail", ids["a"], "run", "support", shared=True)
    await store.claim(tenant, "alice", ids["b"], "private", "support")
    await store.touch(tenant, "alice", ids["c"], "whole domain", "inbox")
    for thread, domain in ((ids["a"], "support"), (ids["b"], "support"), (ids["c"], "inbox")):
        await store.set_approval_waiting(tenant, None, thread, domain, waiting=True)

    rows = await store.list_waiting_shared(tenant, ["inbox"], 10, flagged_domains=["support"])

    assert sorted(r["thread_id"] for r in rows) == sorted([ids["a"], ids["c"]]), "alice's private pause in `support` is not the team's"
    assert [r["thread_id"] for r in await store.list_waiting_shared(tenant, [], 10, flagged_domains=["support"])] == [ids["a"]]


async def test_the_caps_count_the_tenants_team_runs_by_age_and_by_whether_they_wait(store, appdata_url):
    tenant, ids = fresh()
    await store.claim(tenant, "svc-mail", ids["a"], "old run", "support", shared=True)
    await store.claim(tenant, "svc-mail", ids["b"], "new run", "support", shared=True)
    await store.claim(tenant, "alice", ids["c"], "private", "support")
    await store.claim(f"{tenant}-other", "svc-mail", ids["elsewhere"], "another tenant's", "support", shared=True)
    async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
        await conn.execute("UPDATE chat_sessions SET created_at = now() - interval '3 hours' WHERE thread_id = %s", (ids["a"],))
    await store.set_approval_waiting(tenant, None, ids["b"], "support", waiting=True)
    await store.set_approval_waiting(tenant, None, ids["c"], "support", waiting=True)

    assert await store.count_team_runs(tenant) == 2, "the private chat and the other tenant's run are not this tenant's runs"
    assert await store.count_team_runs(tenant, since=datetime.now(UTC) - timedelta(hours=1)) == 1
    assert await store.count_team_runs(tenant, waiting_only=True) == 1, "waiting means marked: the private chat's mark does not count"


async def test_the_expiry_sweep_reads_the_teams_unanswered_runs_across_tenants_oldest_first(store, appdata_url):
    tenant, ids = fresh()
    other = f"{tenant}-other"
    await store.claim(tenant, "svc-mail", ids["a"], "stale run", "support", shared=True)
    await store.claim(other, "svc-mail", ids["b"], "stale run of another tenant", "ops", shared=True)
    await store.claim(tenant, "svc-mail", ids["c"], "fresh run", "support", shared=True)
    await store.claim(tenant, "alice", ids["elsewhere"], "alice's stale private pause", "support")
    for thread, who, domain in ((ids["a"], tenant, "support"), (ids["b"], other, "ops"), (ids["c"], tenant, "support"), (ids["elsewhere"], tenant, "support")):
        await store.set_approval_waiting(who, None, thread, domain, waiting=True)
    async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
        await conn.execute(
            "UPDATE chat_sessions SET last_active_at = now() - interval '2 days' WHERE thread_id = ANY(%s)", ([ids["a"], ids["b"], ids["elsewhere"]],)
        )

    rows = await store.list_expired_waiting(datetime.now(UTC) - timedelta(hours=24), 1000)

    mine = [r for r in rows if r["thread_id"] in set(ids.values())]
    assert sorted((r["thread_id"], r["tenant"], r["principal"], r["domain"], r["title"]) for r in mine) == sorted(
        [(ids["a"], tenant, "svc-mail", "support", "stale run"), (ids["b"], other, "svc-mail", "ops", "stale run of another tenant")]
    ), "the team's stale pauses, whichever tenant: never a person's own, never a fresh run"
    assert len(await store.list_expired_waiting(datetime.now(UTC) - timedelta(hours=24), 1)) == 1, "and the limit is the database's"
