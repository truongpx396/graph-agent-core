"""Retrieval: searching the knowledge base and caching answers, as the agent sees them.

`DocumentIndex` is hybrid search over tenant-scoped documents and per-person memories, plus lookups in the catalog collections (skills,
subagents) that hold no tenant data. The ranking pipeline (dense + sparse, fused, reranked, degrading at each stage) is the adapter's
(`app/adapters/outbound/qdrant/qdrant_store.py`); what the application owns is WHAT may be seen: every search of tenant data carries an `AccessScope`
(`app/core/security.py`), and the adapter MUST apply it as a pre-filter inside the query (constitution Principle I).

The two search methods are separate on purpose. `search` cannot be called without a scope, so a tenant-data search that forgets its scope is a
`TypeError`, not a cross-tenant read. `search_catalog` names the unscoped case, so every place that reads without a tenant is one grep away.

`AnswerCache` is the semantic cache of finished answers, keyed by the caller's tenant and person so one never serves another
(`app/adapters/outbound/redis/semantic_cache.py`). It fails open: a miss and an unreachable cache look the same to the graph.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.security import AccessScope, SecurityCtx
from app.ports.slot import Slot


@dataclass(frozen=True)
class SearchHit:
    """One result: the point's id, its relevance score (the reranker's raw logit when reranking ran, otherwise rank-derived) and its payload."""

    id: str | int
    score: float
    payload: dict[str, Any] = field(default_factory=dict)


# How many texts one dense-embedding call should carry; a caller that wants progress between calls batches by this. The embedding endpoint rejects
# far more than this: 1000 per call broke the local Ollama backend and 700 hung past a minute, while 100 to 500 all worked, with no clear win past ~200.
EMBED_BATCH_SIZE = 200

SparseVector = tuple[list[int], list[float]]  # (indices, values) of a BM25 vector


@dataclass(frozen=True)
class DocumentPoint:
    """One chunk ready to store: its id, both vectors and its payload. The payload carries the tenant, which is how every search later scopes it."""

    point_id: str
    dense_vector: list[float]
    payload: dict[str, Any]
    sparse_vector: SparseVector | None = None


@dataclass(frozen=True)
class IdentityStatus:
    """Where a collection stands against the embedding identity this process is configured for (`absent | adopted | mismatch | verified | unverified`),
    with the two identities when they are known."""

    state: str
    expected: str | None = None
    found: str | None = None


class DocumentIndex(Protocol):
    async def search(
        self,
        query: str,
        *,
        scope: AccessScope,
        topic: str | None = None,
        k: int | None = None,
        rerank: bool = True,
        doc_ids: list[str] | None = None,
        min_score: float | None = None,
    ) -> list[SearchHit]:
        """Hybrid search inside `scope`. `doc_ids` and `topic` only NARROW what the scope already permits. `min_score` is a relevance floor that
        applies only when reranking ran. Degrades (dense only, fused order) rather than failing when a stage is unavailable; raises when the
        collection itself cannot be searched."""
        ...

    async def search_catalog(self, query: str, *, collection: str, k: int | None = None) -> list[SearchHit]:
        """Search a catalog collection that holds no tenant data (the skills and subagents indexes). Never use it for tenant data."""
        ...

    async def ping(self) -> None:
        """Raises if the index's server is unreachable (the readiness probe)."""
        ...

    async def identity_status(self, collection: str | None = None) -> IdentityStatus:
        """An observation for the readiness report, not an access: it never raises over a mismatch and counts nothing."""
        ...


class Embedder(Protocol):
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Dense vectors for stored passages, in order. Send at most `EMBED_BATCH_SIZE` texts per call. Raises when the embedding endpoint fails."""
        ...

    def embed_sparse_batch(self, texts: list[str]) -> list[SparseVector]:
        """Sparse (BM25) vectors for `texts`, in order. Local CPU work: call it off the event loop. Raises on failure; the caller owns the degrade-to-dense-only policy."""
        ...


class DocumentWriter(Protocol):
    async def upsert(self, points: Sequence[DocumentPoint]) -> None:
        """Writes `points` to the live collection by id, so writing the same ids again overwrites instead of duplicating (what lets a retried ingest job repeat safely).
        Raises when the collection was built under another embedding identity."""
        ...

    async def delete_older_versions(self, *, tenant: str, source: str, version: float) -> int:
        """Removes `tenant`'s document chunks of `source` that an ingest OLDER than `version` wrote (epoch seconds; a chunk with no version at all predates the
        field and counts as older), and returns how many. A chunk of `version` itself or of a newer ingest is never touched, so two ingests of one source that
        overlap in time cannot remove each other's writes. Always scoped to `tenant` and to documents (never memories) (PRODUCTION_REVIEW.md R18)."""
        ...

    async def delete_document(self, *, tenant: str, source: str) -> int:
        """Removes every chunk of `source` for `tenant` (documents only) and returns how many; 0 when there was none. The tenant is the caller's, from the
        verified identity, never from a request (Principle I)."""
        ...

    async def delete_facts(self, *, tenant: str, ids: Sequence[str]) -> None:
        """Removes these points of kind `fact` for `tenant` (`app/knowledge/facts_index.py`). An id of another tenant or another kind is not touched."""
        ...


@dataclass(frozen=True)
class CacheScope:
    """Which entries a question may read and which a finished answer is written as (GRAPH_PATTERNS.md pattern 22).

    No scope, or `later=False`: a conversation's FIRST question, whose meaning does not depend on the conversation. It is looked up among that person's
    first questions of every thread, and `thread` (when given) only records where an entry came from.

    `later=True`: a question after the first. "yes" and "and for March?" mean nothing alone, so it is read and written only inside `thread`, never
    across conversations (R33), and only an entry whose answer was grounded (retrieval found passages for the question and the answer used them)
    is kept or served."""

    thread: str | None = None
    later: bool = False


class AnswerCache(Protocol):
    async def get(
        self, ctx: SecurityCtx | None, query: str, *, domain: str, scope: CacheScope | None = None
    ) -> tuple[str, list[dict[str, Any]]] | None:
        """A cached `(answer, citations)` for a semantically close query from the same tenant, person AND domain, or None. The domain is part of the key
        because another domain has another prompt and other tools: the same person asking the same question there must not be handed this one's answer.
        `build_graph` passes the domain's name and the version of what its model is told, so an answer from before a prompt change is not replayed.
        `scope` narrows it for a question after the first (`CacheScope`); a later question with no thread is never answered."""
        ...

    async def set(
        self, ctx: SecurityCtx | None, query: str, answer: str, citations: list[dict[str, Any]], *, domain: str, scope: CacheScope | None = None
    ) -> None:
        """Remembers a finished answer for `domain`, under `scope`. Best effort."""
        ...

    async def knowledge_changed(self, tenant: str) -> None:
        """`tenant`'s documents or published pages just changed, and search already has the new text: no answer cached before now is served again.
        Best effort, never raises. Whoever writes to or deletes from the document index calls it, last."""
        ...

    async def forget_domain(self, tenant: str, domain: str, *, dry_run: bool = False) -> int:
        """Removes every cached answer written for `tenant`'s `domain`, whoever asked it and whichever embedding identity wrote it, and returns how many
        (`dry_run`: only counts). Unlike `get` and `set` it does NOT fail open: a caller that asks for this wants to know it did not happen."""
        ...


document_index: Slot[DocumentIndex] = Slot("document_index", DocumentIndex)
embedder: Slot[Embedder] = Slot("embedder", Embedder)
document_writer: Slot[DocumentWriter] = Slot("document_writer", DocumentWriter)
answer_cache: Slot[AnswerCache] = Slot("answer_cache", AnswerCache)
