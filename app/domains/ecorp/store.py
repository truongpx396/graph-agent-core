"""The Ecorp domain's data access, as the adapter of its two ports (`app/domains/ecorp/ports.py`): the knowledge-base write behind `add_note`
(embed, then upsert one Qdrant point) and the employee directory read behind `query_employees` (SQL).

This module is bound at the composition root as `KnowledgeBase` and `EmployeeDirectory`: the module itself is the adapter, its functions looked up at call
time. It stamps what the caller passes (`tenant`) onto the point and nothing else; which id a point gets and what is
returned to the model are the use cases' (`usecases.py`).
"""
from typing import Any

from app.adapters.outbound.embeddings.embeddings import (
    embed_document,
    sparse_vector_or_none,
)
from app.adapters.outbound.qdrant import qdrant_store
from app.platform import sql_store


async def add_note(point_id: str, title: str, content: str, topic: str, tenant: str) -> None:
    """Embed and upsert one tenant-wide document point."""
    text = f"{title}: {content}"
    point = qdrant_store.build_point(
        point_id=point_id,
        dense_vector=await embed_document(text),
        sparse_vector=await sparse_vector_or_none(text),
        payload={
            "text": text,
            "topic": topic,
            "title": title,
            "kind": "document",
            "tenant": tenant,
        },
    )
    await qdrant_store.upsert([point])


async def query_employees(tenant: str, department: str | None, name_contains: str | None, limit: int) -> list[dict[str, Any]]:
    return await sql_store.query_employees(tenant=tenant, department=department, name_contains=name_contains, limit=limit)
