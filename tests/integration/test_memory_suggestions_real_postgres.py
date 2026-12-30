"""`PgMemorySuggestionStore` against a REAL Postgres (RETRIEVAL_AND_MODEL_PATTERNS.md 223): the claim, the conflicts and the boundaries are the statements'. Self-skips without
Docker, like every `integration` test."""
import asyncio
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest

from app.adapters.outbound.postgres import memory_suggestions as pg
from app.ports.outbound.memory_suggestions import Suggestion
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration
STORE = pg.PgMemorySuggestionStore()
EUR, HANOI = Suggestion("s1", "Prefers EUR", "in EUR please"), Suggestion("s2", "Works in Hanoi", "I work in Hanoi")


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop, which an async one could not


@pytest.fixture
async def connect(monkeypatch, appdata_url):
    await reapply(appdata_url, "52-memory-suggestions.sql")
    await reapply(appdata_url, "52-memory-suggestions.sql")  # re-runnable: every `up` and release applies it again

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url, autocommit=True) as conn:
            yield conn

    monkeypatch.setattr(pg, "get_connection", get_connection)
    return get_connection


@pytest.fixture
def tenant() -> str:
    return f"tenant-{uuid.uuid4().hex[:8]}"


async def _finish(tenant, *found, thread="t1", principal="ana", read="m1"):
    return await STORE.finish_look(tenant=tenant, principal=principal, domain="ecorp", thread_id=thread, read_up_to=read, found=found)


async def test_one_look_at_a_time_and_the_next_only_when_it_is_due(connect, tenant):
    assert sorted(await asyncio.gather(*(STORE.claim_look(tenant, "t1", 10) for _ in range(4)))) == [False, False, False, True]
    assert await STORE.read_up_to(tenant, "t1") is None
    await _finish(tenant, EUR)
    async with connect() as conn:
        await conn.execute("UPDATE memory_looks SET looked_at = now() - interval '11 minutes' WHERE tenant = %s", (tenant,))
    assert await STORE.claim_look(tenant, "t1", 10) is True
    assert await STORE.read_up_to(tenant, "t1") == "m1", "claiming the next look keeps how far the last one read"


async def test_a_suggestion_is_added_once_and_its_answer_stands(connect, tenant):
    await STORE.claim_look(tenant, "t1", 10)
    assert await _finish(tenant, EUR, HANOI) == 2
    assert await STORE.list_open(tenant, "ana", "t1") == [EUR, HANOI]
    await STORE.answer(tenant, "ana", "s1", "dismissed")
    assert await _finish(tenant, EUR, read="m2") == 0
    assert await STORE.list_open(tenant, "ana", "t1") == [HANOI]
    assert sorted(await STORE.recent_facts(tenant, "ana", 10)) == [EUR.fact, HANOI.fact]
    assert await STORE.get(tenant, "ana", "t1", "s1") == EUR, "one answered can be answered again"


async def test_nobody_else_sees_or_answers_it_and_it_goes_with_the_conversation(connect, tenant):
    await STORE.claim_look(tenant, "t1", 10)
    await _finish(tenant, EUR)
    for who in ((tenant, "lee"), (f"{tenant}-other", "ana")):
        assert await STORE.list_open(*who, "t1") == [] and await STORE.get(*who, "t1", "s1") is None and await STORE.recent_facts(*who, 10) == []
        await STORE.answer(*who, "s1", "saved")
    assert await STORE.list_open(tenant, "ana", "t1") == [EUR]

    await STORE.delete_thread(tenant, "t1")
    await STORE.delete_thread(tenant, "t1")  # idempotent
    assert await STORE.list_open(tenant, "ana", "t1") == [] and await STORE.read_up_to(tenant, "t1") is None
    assert await _finish(tenant, EUR) == 0, "a look that ends after the conversation was deleted brings nothing back"
