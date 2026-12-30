"""Cross-session memory in Qdrant: writing one person's memory, and its scoped, audited deletion (pattern 33, extending pattern 18's "a memory must be removable").
`QdrantPersonMemories` is the `PersonMemories` port (`app/ports/outbound/memories.py`): what a person's own yes writes, and their taking it back.
`qdrant_store.py::delete_by_filter` is the low-level mechanism;
`delete_memories` builds the correctly-scoped, correctly-audited selector
on top of it.

Deliberately NOT an agent-facing tool — an LLM deciding to delete a
principal's memories is a harder trust question than the retrieval/write
gating this app already does. Called directly by a trusted OPERATIONAL
caller (a data-subject-request handler, a retention sweep), or for the
person who takes back their own memory (pattern 223), never the graph.
"""
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from qdrant_client.models import (
    DatetimeRange,
    FieldCondition,
    Filter,
    HasIdCondition,
    MatchValue,
)

from app.adapters.outbound.embeddings.embeddings import (
    embed_document,
    sparse_vector_or_none,
)
from app.adapters.outbound.qdrant import qdrant_store
from app.core import metrics
from app.core.security import SecurityCtx, valid_ctx

logger = logging.getLogger(__name__)


async def delete_memories(
    ctx: SecurityCtx,
    *,
    memory_id: str | None = None,
    older_than_days: int | None = None,
    target_principal: str | None = None,
) -> int:
    """Delete memories matching EXACTLY ONE selector — `memory_id` (a
    single memory) or `older_than_days` (older than N days). Never both,
    never neither: an ambiguous selector is REFUSED (raises `ValueError`),
    never silently narrowed or ignored.

    Always scoped to `ctx["tenant"]`. `target_principal` defaults to
    `ctx["principal"]`; passing a different one lets a trusted operational
    caller target another principal WITHIN THE SAME TENANT (e.g. a
    departed employee's data-subject-request) — this module does not
    itself authenticate that entitlement.

    Returns the count removed. Every call (refused or not) is recorded via
    `agent_memory_deletion_total{outcome=...}` (no tenant/principal in the
    metric label) plus a structured log line that does carry them.
    """
    if not valid_ctx(ctx):
        metrics.agent_memory_deletion_total.labels(outcome="refused").inc()
        raise ValueError("a valid ctx is required to delete memories")
    if (memory_id is None) == (older_than_days is None):
        metrics.agent_memory_deletion_total.labels(outcome="refused").inc()
        logger.warning(
            "memory deletion refused: ambiguous selector",
            extra={"tenant": ctx["tenant"], "has_memory_id": memory_id is not None,
                   "has_older_than_days": older_than_days is not None},
        )
        raise ValueError(
            "delete_memories requires EXACTLY ONE of memory_id or older_than_days"
        )

    principal = target_principal or ctx["principal"]
    must: list[Any] = [
        FieldCondition(key="tenant", match=MatchValue(value=ctx["tenant"])),
        FieldCondition(key="kind", match=MatchValue(value="memory")),
        FieldCondition(key="owner", match=MatchValue(value=principal)),
    ]
    if memory_id is not None:
        must.append(HasIdCondition(has_id=[memory_id]))
    else:
        cutoff = datetime.now(UTC) - timedelta(days=cast(int, older_than_days))
        must.append(FieldCondition(key="created_at", range=DatetimeRange(lt=cutoff)))

    selector = Filter(must=must)
    # count-then-delete: Qdrant's delete call doesn't return a row count,
    # and retrieving full points just to count them is more expensive.
    # Accepts a narrow race (concurrent write between count and delete) as
    # a demo-scope tradeoff.
    count = await qdrant_store.count_by_filter(selector)
    await qdrant_store.delete_by_filter(selector)

    logger.info(
        "memory_deleted",
        extra={
            "tenant": ctx["tenant"],
            "principal": principal,
            "selector": "memory_id" if memory_id is not None else "older_than_days",
            "count": count,
        },
    )
    metrics.agent_memory_deletion_total.labels(outcome="deleted").inc()
    return count


class QdrantPersonMemories:
    async def add(self, ctx: SecurityCtx, memory_id: str, content: str, created_at: datetime) -> None:
        point = qdrant_store.build_point(
            point_id=memory_id,
            dense_vector=await embed_document(content),
            sparse_vector=await sparse_vector_or_none(content),
            payload={"text": content, "kind": "memory", "tenant": ctx["tenant"], "owner": ctx["principal"], "created_at": created_at.isoformat()},
        )
        await qdrant_store.upsert([point])

    async def forget(self, ctx: SecurityCtx, memory_id: str) -> int:
        return await delete_memories(ctx, memory_id=memory_id)
