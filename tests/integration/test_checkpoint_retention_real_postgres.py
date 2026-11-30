"""Deleting a conversation against a REAL Postgres, directly and through a real PgBouncer in transaction mode (PRODUCTION_REVIEW.md R11).

`AsyncPostgresSaver.adelete_thread` runs its three DELETEs in a psycopg pipeline, which is the kind of thing a transaction pooler can break, so the same
checks run through the shipped pooler (`tests/containers.py::ensure_pgbouncer`) as well as straight to Postgres. They prove:

- a thread's rows are gone from all three of the saver's tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`), and another thread's are not;
- the real sweep, over the real session directory and the real saver, removes what is old and keeps what is not, paging through a backlog with tied
  timestamps with the keyset the hermetic tests only pin as SQL text;
- a conversation's ratings go with it, by its owner or by the sweep, and no other conversation's do.

Needs Docker (self-skips without it)."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from langgraph.checkpoint.base import empty_checkpoint

from app.adapters.outbound.postgres import checkpointing as pg_checkpointing
from app.adapters.outbound.postgres import feedback as pg_feedback
from app.adapters.outbound.postgres import sessions as pg_sessions
from app.agent.runtime import sessions
from app.agent.runtime.retention import sweep_inactive_conversations
from app.ports.outbound.checkpointing import checkpointing
from app.ports.outbound.feedback import feedback_store
from app.ports.outbound.jobs import turn_queue
from app.ports.outbound.sessions import session_store
from tests.containers import ensure_pgbouncer, ensure_postgres

pytestmark = [pytest.mark.integration, pytest.mark.xdist_group("pgbouncer")]

TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


@pytest.fixture(params=["direct", "through-the-pooler"])
def urls(request) -> dict[str, str]:
    """The checkpointer database's URL as the app would use it, and a direct one for counting rows."""
    postgres = ensure_postgres()
    if request.param == "direct":
        return {"app": postgres["checkpointer_database_url"], "direct": postgres["checkpointer_database_url"], "appdata": postgres["appdata_database_url"]}
    pooler = ensure_pgbouncer()
    return {"app": pooler["checkpointer_database_url"], "direct": postgres["checkpointer_database_url"], "appdata": postgres["appdata_database_url"]}


@pytest.fixture
async def adapter(urls, monkeypatch):
    monkeypatch.setattr(pg_checkpointing, "CHECKPOINTER_DATABASE_URL", urls["app"])
    adapter = pg_checkpointing.PgCheckpointing()
    await adapter.open()
    yield adapter
    await adapter.close()


async def _write_thread(saver, thread_id: str, steps: int = 3) -> None:
    """`steps` checkpoints with a message list in a channel (so a blob is stored, as every real turn does) and one pending write."""
    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    for step in range(steps):
        checkpoint = {**empty_checkpoint(), "channel_values": {"messages": [f"message {i}" for i in range(step + 1)]}, "channel_versions": {"messages": str(step + 1)}}
        config = await saver.aput(config, checkpoint, {"source": "loop", "step": step, "writes": {}, "parents": {}}, {"messages": str(step + 1)})
    await saver.aput_writes(config, [("messages", "pending")], task_id=f"task-{thread_id}")


async def _rows(direct_url: str, thread_id: str) -> dict[str, int]:
    async with await psycopg.AsyncConnection.connect(direct_url, autocommit=True) as conn:
        return {
            table: (await (await conn.execute(f"SELECT count(*) FROM {table} WHERE thread_id = %s", (thread_id,))).fetchone())[0]
            for table in TABLES
        }


async def test_deleting_a_thread_removes_its_rows_from_all_three_tables_and_only_its_own(adapter, urls):
    saver = adapter._saver
    mine, other = f"retention-{uuid.uuid4().hex}", f"retention-{uuid.uuid4().hex}"
    await _write_thread(saver, mine)
    await _write_thread(saver, other, steps=2)
    before = await _rows(urls["direct"], mine)
    assert all(count > 0 for count in before.values()), f"the setup wrote nothing to one of the tables: {before}"
    other_before = await _rows(urls["direct"], other)

    await adapter.delete_thread(mine)

    assert await _rows(urls["direct"], mine) == dict.fromkeys(TABLES, 0)
    assert await _rows(urls["direct"], other) == other_before, "another conversation's rows are untouched"


async def test_deleting_a_thread_that_has_no_rows_is_not_an_error_and_can_be_repeated(adapter):
    thread = f"retention-{uuid.uuid4().hex}"

    await adapter.delete_thread(thread)
    await adapter.delete_thread(thread)


async def test_the_sweep_over_the_real_session_directory_and_saver_removes_what_is_old_and_keeps_what_is_not(adapter, urls, monkeypatch):
    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(urls["appdata"], autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg_sessions, "get_connection", get_connection)
    monkeypatch.setattr(pg_feedback, "get_connection", get_connection)
    tenant = f"tenant-{uuid.uuid4().hex[:8]}"  # a tenant of this test's own: the sweep spans tenants, so only these rows may be assumed
    stamp = datetime.now(UTC) - timedelta(days=60)
    old = [f"old-{uuid.uuid4().hex}" for _ in range(5)]
    fresh = f"fresh-{uuid.uuid4().hex}"
    async with get_connection() as conn:
        for thread in old:  # the SAME timestamp for all of them: the thread id has to break the tie when a page ends between two
            await conn.execute(
                "INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain, last_active_at) VALUES (%s, %s, 'alice', 't', 'ecorp', %s)",
                (thread, tenant, stamp),
            )
        await conn.execute("INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain) VALUES (%s, %s, 'alice', 't', 'ecorp')", (fresh, tenant))
    for thread in (*old, fresh):
        await _write_thread(adapter._saver, thread, steps=1)
    await _rate(tenant, old[0])
    await _rate(tenant, fresh)

    with session_store.overriding(pg_sessions.PgSessionStore()), checkpointing.overriding(adapter), feedback_store.overriding(pg_feedback.PgFeedbackStore()):
        result = await sweep_inactive_conversations(retention_days=30, batch_size=2)

    assert result.deleted >= 5 and result.revived == 0 and result.complete
    for thread in old:
        assert await _rows(urls["direct"], thread) == dict.fromkeys(TABLES, 0)
    assert all(count > 0 for count in (await _rows(urls["direct"], fresh)).values()), "a conversation inside its retention keeps its checkpoints"
    assert (await _rated(tenant, old[0]), await _rated(tenant, fresh)) == (False, True), "a swept conversation takes its ratings, a kept one keeps them"
    async with get_connection() as conn:
        left = [row[0] for row in await (await conn.execute("SELECT thread_id FROM chat_sessions WHERE tenant = %s", (tenant,))).fetchall()]
    assert left == [fresh]


async def _rate(tenant: str, thread: str) -> None:
    await pg_feedback.PgFeedbackStore().record(
        tenant=tenant, principal="alice", domain="ecorp", thread_id=thread, answer_ref="id:a1", rating="down", comment="wrong", request_id=None
    )


async def _rated(tenant: str, thread: str) -> bool:
    return bool(await pg_feedback.PgFeedbackStore().ratings(tenant, "alice", thread))


class _IdleQueue:
    async def is_thread_busy(self, thread_id: str) -> bool:
        return False


async def test_the_owner_deletes_a_conversation_through_the_real_stores_and_nobody_else_can(adapter, urls, monkeypatch):
    """`DELETE /chat/sessions/{id}` end to end below the HTTP layer: the real session directory and the real saver. The row delete is scoped to tenant, person
    and domain in SQL, so a caller who is not the owner removes nothing even if an id reached it (R11, part 2)."""
    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(urls["appdata"], autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg_sessions, "get_connection", get_connection)
    monkeypatch.setattr(pg_feedback, "get_connection", get_connection)
    thread = f"owned-{uuid.uuid4().hex}"
    alice = {"tenant": "acme", "principal": "alice", "claims": {}}
    mallory = {"tenant": "acme", "principal": "mallory", "claims": {}}
    async with get_connection() as conn:
        await conn.execute("INSERT INTO chat_sessions (thread_id, tenant, principal, title, domain) VALUES (%s, 'acme', 'alice', 't', 'ecorp')", (thread,))
    await _write_thread(adapter._saver, thread)
    kept = f"kept-{uuid.uuid4().hex}"
    await _rate("acme", thread)
    await _rate("acme", kept)

    store = pg_sessions.PgSessionStore()
    with session_store.overriding(store), checkpointing.overriding(adapter), turn_queue.overriding(_IdleQueue()), feedback_store.overriding(pg_feedback.PgFeedbackStore()):
        assert await store.delete("acme", "mallory", thread, "ecorp") is False, "the SQL itself refuses a row that is not the caller's"
        assert await store.delete("globex", "alice", thread, "ecorp") is False
        assert await store.delete("acme", "alice", thread, "sales") is False
        assert await sessions.delete_session(mallory, thread) is False
        assert all(count > 0 for count in (await _rows(urls["direct"], thread)).values()), "nothing reached the checkpointer for a caller who is not the owner"
        assert await _rated("acme", thread), "nor the ratings"

        assert await sessions.delete_session(alice, thread) is True

    assert await _rows(urls["direct"], thread) == dict.fromkeys(TABLES, 0)
    assert (await _rated("acme", thread), await _rated("acme", kept)) == (False, True)
    async with get_connection() as conn:
        assert await (await conn.execute("SELECT 1 FROM chat_sessions WHERE thread_id = %s", (thread,))).fetchone() is None
