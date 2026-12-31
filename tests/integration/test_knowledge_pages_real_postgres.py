"""`PgKnowledgeStore` against a REAL Postgres (specs/039): the cases the in-memory fake is held to, and what only the server can answer. Self-skips without Docker."""
import asyncio
from contextlib import asynccontextmanager

import psycopg
import pytest

from app.adapters.outbound.postgres import knowledge_pages as pg
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply
from tests.knowledge import store_cases as cases

# One worker for all of them: they share a database, and claiming a document takes the oldest of ANY tenant, so on two workers one test took what another had just queued.
pytestmark = [pytest.mark.integration, pytest.mark.xdist_group("knowledge-store")]


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]


@pytest.fixture
async def store(monkeypatch, appdata_url):
    await reapply(appdata_url, "54-knowledge-pages.sql")

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:  # not autocommit: one block is one transaction, as in production
            yield conn

    monkeypatch.setattr(pg, "get_connection", get_connection)
    return pg.PgKnowledgeStore()


@pytest.mark.parametrize("case", cases.CASES, ids=lambda c: c.__name__)
async def test_postgres(case, store):
    await case(store)


async def test_two_readers_never_take_one_document_and_a_dead_ones_is_taken_over(store):
    tenant = cases._tenant()
    await cases.upload(store, tenant)
    taken = await asyncio.gather(*(store.claim_document(lease_seconds=600, max_attempts=3) for _ in range(4)))
    assert [d.tenant for d in taken if d and d.tenant == tenant] == [tenant]
    [first] = [d for d in taken if d and d.tenant == tenant]

    async def lease_runs_out():
        async with pg.get_connection() as conn:
            await conn.execute("UPDATE kp_documents SET lease_until = now() - interval '1 second' WHERE tenant = %s", (tenant,))

    await lease_runs_out()
    second = await cases._claim(store, tenant)
    assert second.attempts == 2
    assert await store.finish_document(first, [cases.fact(first, 0)], dropped=0) == [], "the first reader woke up too late"
    await store.release_document(second, error="the model did not answer", failed=False)
    assert await cases._claim(store, tenant) is None, "tried again later, not at once"
    await lease_runs_out()
    assert (await cases._claim(store, tenant)).attempts == 3
    await lease_runs_out()
    assert await cases._claim(store, tenant) is None
    [doc] = await store.documents(tenant, 10)
    assert (doc.status, doc.error) == ("failed", "the model did not answer")


async def test_two_uploads_of_one_file_at_once_leave_one_newest_version(store):
    tenant = cases._tenant()
    await asyncio.gather(*(cases.upload(store, tenant, f"Hotels are capped at {n} dollars a night.", at=n) for n in range(1, 6)))

    [doc] = await store.documents(tenant, 10)
    assert (await cases._claim(store, tenant)).sentences == ["Hotels are capped at 5 dollars a night."], "the one queued last"
    assert doc.queued_at == cases.START + cases.timedelta(minutes=5)
