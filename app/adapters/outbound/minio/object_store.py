"""Object storage for uploaded documents (production ingestion pipeline) —
a thin wrapper around the MinIO SDK, not boto3: smaller,
purpose-built for put/get/bucket-exists against one S3-compatible
target, avoiding boto3's much larger AWS SDK tree. The SDK speaks plain S3, so
the server behind it is whichever one the deployment runs: RustFS in the dev
stack (docker-compose's `rustfs` service, which replaced the MinIO server after
its image stopped being published), DigitalOcean Spaces in production. The
`MINIO_*` settings and this package's name stay for that reason.

An S3 server, not a local-disk volume: real
blob-storage semantics (bucket/key model, multi-instance-ready) —
consistent with this app's self-hosted-backing-store posture elsewhere
(Qdrant, Redis Stack, Postgres).

Lazy client + lazy bucket creation (`ensure_bucket()`, idempotent) — same
shape as `qdrant_store.py`/`semantic_cache.py`'s own backing-store setup,
so importing this module never implies a network dependency.
"""
import io
import logging
from contextlib import AbstractContextManager

from minio import Minio
from opentelemetry.trace import SpanKind

from app.core import spans
from app.core.config import (
    MINIO_ACCESS_KEY,
    MINIO_BUCKET,
    MINIO_ENDPOINT,
    MINIO_SECRET_KEY,
    MINIO_SECURE,
)

logger = logging.getLogger(__name__)

_client: Minio | None = None
_bucket_ready = False


def _traced(operation: str) -> AbstractContextManager[object]:
    """The MinIO SDK speaks HTTP through urllib3, which is not instrumented: a span by hand, with no bucket or key in it."""
    return spans.span(f"minio {operation}", kind=SpanKind.CLIENT, attributes={"peer.service": "minio"})


def get_client() -> Minio:
    global _client
    if _client is None:
        _client = Minio(
            MINIO_ENDPOINT,
            access_key=MINIO_ACCESS_KEY,
            secret_key=MINIO_SECRET_KEY,
            secure=MINIO_SECURE,
        )
    return _client


def ensure_bucket(client: Minio | None = None) -> None:
    """Idempotent: creates the bucket on first use, in whichever process
    reaches it first — same shape as `qdrant_store.py::ensure_collection`
    and `semantic_cache.py::_ensure_index`."""
    global _bucket_ready
    if _bucket_ready:
        return
    client = client or get_client()
    if not client.bucket_exists(MINIO_BUCKET):
        client.make_bucket(MINIO_BUCKET)
    _bucket_ready = True


def upload_bytes(key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
    """Write `data` to `key` in the shared bucket, creating the bucket
    first if this is the first write this process has made."""
    client = get_client()
    ensure_bucket(client)
    with _traced("put_object"):
        client.put_object(MINIO_BUCKET, key, io.BytesIO(data), length=len(data), content_type=content_type)


def delete_object(key: str) -> None:
    """Best-effort compensating delete for a key this process itself just
    wrote via `upload_bytes` — the caller (`app/adapters/inbound/api/routers/ingest.py::ingest_upload`)
    uses this when the job publish AFTER a successful upload then fails,
    so the blob doesn't outlive the job that was supposed to consume it.
    Never raises: a failed cleanup here must not turn an already-reported
    upload failure into a second, more confusing one — same "cleanup is
    optional" posture as `queue.py::delete_results_stream`. Idempotent by
    MinIO's own semantics (removing an already-gone key is a no-op).
    """
    try:
        with _traced("remove_object"):
            get_client().remove_object(MINIO_BUCKET, key)
    except Exception as exc:  # noqa: BLE001 - best-effort cleanup, never worth failing the caller over
        logger.warning(
            "object_store_delete_failed", extra={"key": key, "error_class": type(exc).__name__}
        )


def download_bytes(key: str) -> bytes:
    """Read `key` back out. Raises (does not degrade) on a missing key or
    unreachable MinIO — unlike `semantic_cache.py`'s read path, a failure
    here means the caller (`ingest_worker.py`) must report a real job
    failure, not silently skip."""
    client = get_client()
    with _traced("get_object"):
        response = client.get_object(MINIO_BUCKET, key)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()


def list_keys(prefix: str) -> list[str]:
    """Every key under `prefix` in the shared bucket. Raises on an unreachable MinIO (a caller deleting by name must not report "nothing there" for a store it
    could not read). An empty bucket, or one not yet created, is an empty list."""
    client = get_client()
    if not client.bucket_exists(MINIO_BUCKET):
        return []
    return [obj.object_name for obj in client.list_objects(MINIO_BUCKET, prefix=prefix, recursive=True) if obj.object_name]


class MinioObjectStore:
    """The `ObjectStore` adapter (`app/ports/outbound/storage.py`). The module's functions are looked up at call time, which is how their tests patch them."""

    def upload_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        upload_bytes(key, data, content_type)

    def delete_object(self, key: str) -> None:
        delete_object(key)

    def download_bytes(self, key: str) -> bytes:
        return download_bytes(key)

    def list_keys(self, prefix: str) -> list[str]:
        return list_keys(prefix)
