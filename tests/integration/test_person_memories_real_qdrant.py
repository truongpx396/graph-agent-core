"""`QdrantPersonMemories` against a REAL Qdrant (RETRIEVAL_AND_MODEL_PATTERNS.md 223): what a person's yes writes is what their later recall reads, and only they can take it back."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.outbound.qdrant import memory, qdrant_store
from app.core.security import AccessScope, SecurityCtx
from tests.containers import ensure_qdrant

pytestmark = pytest.mark.integration
VECTOR = [0.1, 0.2, 0.3]
ALICE: SecurityCtx = {"tenant": "acme", "principal": "alice"}
BOB: SecurityCtx = {"tenant": "acme", "principal": "bob"}
ALICE_ELSEWHERE: SecurityCtx = {"tenant": "globex", "principal": "alice"}


@pytest.fixture
async def collection(monkeypatch):
    monkeypatch.setattr(qdrant_store, "QDRANT_URL", ensure_qdrant()["qdrant_url"])
    name = f"memories-{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(qdrant_store, "COLLECTION", name)

    async def dense(_text):
        return VECTOR

    async def sparse(_text):
        return None

    monkeypatch.setattr(memory, "embed_document", dense)
    monkeypatch.setattr(memory, "sparse_vector_or_none", sparse)
    await qdrant_store.create_physical(name, 3)
    yield name
    await qdrant_store.get_client().delete_collection(name)


async def _recalled(collection, ctx) -> list[str]:
    scope = AccessScope(tenant=ctx["tenant"], kind="memory", owner=ctx["principal"], created_after=datetime.now(UTC) - timedelta(days=365))
    found = await qdrant_store.get_client().query_points(
        collection_name=collection, query=VECTOR, using=qdrant_store.DENSE_VECTOR_NAME, query_filter=qdrant_store.scope_filter(scope), limit=50
    )
    return [point.payload["text"] for point in found.points]


async def test_a_saved_fact_is_recalled_for_its_owner_alone_and_saving_it_twice_is_one_memory(collection):
    store, fact_id = memory.QdrantPersonMemories(), str(uuid.uuid4())
    await store.add(ALICE, fact_id, "Prefers EUR", datetime.now(UTC))
    await store.add(ALICE, fact_id, "Prefers EUR", datetime.now(UTC))

    assert await _recalled(collection, ALICE) == ["Prefers EUR"]
    assert await _recalled(collection, BOB) == await _recalled(collection, ALICE_ELSEWHERE) == []


async def test_only_its_owner_can_have_a_fact_forgotten(collection):
    store, fact_id = memory.QdrantPersonMemories(), str(uuid.uuid4())
    await store.add(ALICE, fact_id, "Prefers EUR", datetime.now(UTC))

    await store.forget(BOB, fact_id)
    await store.forget(ALICE_ELSEWHERE, fact_id)
    assert await _recalled(collection, ALICE) == ["Prefers EUR"]

    await store.forget(ALICE, fact_id)
    assert await _recalled(collection, ALICE) == []
