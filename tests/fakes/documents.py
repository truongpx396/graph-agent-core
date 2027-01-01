"""Fakes for `DocumentWriter` and `AnswerCache` (`app/ports/outbound/retrieval.py`) and `ObjectStore` (`app/ports/outbound/storage.py`).

The writer's deletes mean what `qdrant_store.document_filter` means (tenant, `kind == "document"`, source, and for an older-than delete `ingested_at` below the
version or absent), and `tests/integration/test_document_delete_real_qdrant.py` runs the same cases against a real Qdrant: a fake that drifted from the
adapter would pass here and fail there."""
from collections.abc import Callable, Sequence
from typing import Any

from app.core.knowledge_pages import plain
from app.core.security import AccessScope, SecurityCtx
from app.ports.outbound.retrieval import CacheScope, DocumentPoint, SearchHit


class InMemoryDocumentWriter:
    """Keeps every stored point in `points`, by id. `fail_upsert` / `fail_delete` make the next call of that kind raise, to script a store that is down."""

    def __init__(self) -> None:
        self.points: dict[str, dict[str, Any]] = {}
        self.deletes: list[tuple[str, str, float | None]] = []
        self.fail_upsert: Exception | None = None
        self.fail_delete: Exception | None = None

    async def upsert(self, points: Sequence[DocumentPoint]) -> None:
        if self.fail_upsert is not None:
            raise self.fail_upsert
        for point in points:
            self.points[point.point_id] = dict(point.payload)

    async def delete_older_versions(self, *, tenant: str, source: str, version: float) -> int:
        return self._delete(tenant, source, version)

    async def delete_document(self, *, tenant: str, source: str) -> int:
        return self._delete(tenant, source, None)

    def _delete(self, tenant: str, source: str, older_than: float | None) -> int:
        self.deletes.append((tenant, source, older_than))
        if self.fail_delete is not None:
            raise self.fail_delete
        doomed = [
            point_id
            for point_id, payload in self.points.items()
            if payload.get("tenant") == tenant
            and payload.get("kind") == "document"
            and payload.get("source") == source
            and (older_than is None or not payload.get("ingested_at", float("-inf")) >= older_than)
        ]
        for point_id in doomed:
            del self.points[point_id]
        return len(doomed)

    async def delete_facts(self, *, tenant: str, ids: Sequence[str]) -> None:
        for point_id in ids:
            if self.points.get(point_id, {}).get("tenant") == tenant and self.points[point_id].get("kind") == "fact":
                del self.points[point_id]

    async def search(self, query: str, *, scope: AccessScope, k: int | None = None, **_: object) -> list[SearchHit]:
        """A search over the points, by shared words, for a test that writes and then finds. Only the scope's tenant and kind, as the adapter's filter does."""
        words = set(plain(query).split())
        found = [(len(words & set(plain(p.get("text", "")).split())), i, p) for i, p in self.points.items() if (p.get("tenant"), p.get("kind")) == (scope.tenant, scope.kind)]
        return [SearchHit(id=i, score=float(n), payload=p) for n, i, p in sorted(found, key=lambda f: -f[0])[: k or 8] if n]

    def ids_of(self, *, tenant: str, source: str) -> set[str]:
        return {i for i, p in self.points.items() if p.get("tenant") == tenant and p.get("source") == source}


class ForgetfulAnswerCache:
    """An `AnswerCache` that holds nothing and keeps which tenants it was told had changed. `seen`, when set, is called at that moment, for a test of what was true by then."""

    def __init__(self) -> None:
        self.changed: list[str] = []
        self.seen: Callable[[], None] | None = None

    async def get(self, ctx: SecurityCtx | None, query: str, *, domain: str, scope: CacheScope | None = None) -> tuple[str, list[dict[str, Any]]] | None:
        return None

    async def set(self, ctx: SecurityCtx | None, query: str, answer: str, citations: list[dict[str, Any]], *, domain: str, scope: CacheScope | None = None) -> None:
        return None

    async def knowledge_changed(self, tenant: str) -> None:
        self.changed.append(tenant)
        if self.seen is not None:
            self.seen()

    async def forget_domain(self, tenant: str, domain: str, *, dry_run: bool = False) -> int:
        return 0


class InMemoryObjectStore:
    """Keeps blobs in `objects`. `fail_list` makes `list_keys` raise, to script a store that is down."""

    def __init__(self, keys: Sequence[str] = ()) -> None:
        self.objects: dict[str, bytes] = dict.fromkeys(keys, b"")
        self.fail_list: Exception | None = None

    def upload_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        self.objects[key] = data

    def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)

    def download_bytes(self, key: str) -> bytes:
        return self.objects[key]

    def list_keys(self, prefix: str) -> list[str]:
        if self.fail_list is not None:
            raise self.fail_list
        return [key for key in self.objects if key.startswith(prefix)]
