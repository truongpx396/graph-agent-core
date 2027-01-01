"""The search copy of the facts: how a new one finds the known one it repeats, changes or contradicts. Points of kind `fact` in the documents collection, which no document search returns
(`AccessScope.kind` is in every filter). Only ids are read back from it and the rows come from Postgres, so a point that is out of date finds nothing wrong, and losing them all costs only
missed matches until the documents are read again."""
from collections.abc import Sequence

from app.core.security import DEFAULT_POLICY, SecurityCtx
from app.ingestion.ingestor import sparse_vectors_or_none
from app.ports.outbound.knowledge_pages import Fact, knowledge_store
from app.ports.outbound.retrieval import (
    EMBED_BATCH_SIZE,
    DocumentPoint,
    document_index,
    document_writer,
    embedder,
)


async def nearest(ctx: SecurityCtx, statement: str, limit: int) -> list[Fact]:
    """The tenant's facts nearest in meaning and words that are on a page or waiting to be, best first."""
    # More than asked for: some of what the index finds has been turned down or replaced since.
    hits = await document_index.get().search(statement, scope=DEFAULT_POLICY.lower(ctx, "facts"), k=limit * 2, rerank=False)
    ids = [str(h.id).replace("-", "") for h in hits]  # the store gives a UUID back with dashes
    rows = {f.id: f for f in await knowledge_store.get().facts(ctx["tenant"], ids=ids, states=("waiting", "accepted"))} if ids else {}
    return [rows[i] for i in ids if i in rows][:limit]


async def put(tenant: str, facts: Sequence[Fact]) -> None:
    """A repeat is not indexed: the fact it repeats already is."""
    wanted = [f for f in facts if f.state in ("waiting", "accepted")]
    for start in range(0, len(wanted), EMBED_BATCH_SIZE):
        batch = wanted[start : start + EMBED_BATCH_SIZE]
        texts = [f.statement for f in batch]
        vectors, sparse = await embedder.get().embed_documents(texts), await sparse_vectors_or_none(texts)
        await document_writer.get().upsert([
            DocumentPoint(point_id=f.id, dense_vector=vectors[i], payload={"tenant": tenant, "kind": "fact", "text": f.statement}, sparse_vector=sparse[i] if sparse else None)
            for i, f in enumerate(batch)
        ])


async def remove(tenant: str, fact_ids: Sequence[str]) -> None:
    if fact_ids:
        await document_writer.get().delete_facts(tenant=tenant, ids=fact_ids)
