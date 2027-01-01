"""General-purpose Ingestor: files, URLs, or raw text → retrievable, citable
Qdrant points (GRAPH_PATTERNS.md pattern 24). `scripts/tools/seed.py`
(`make ingest`) is just this module's `ingest_text` called once per sample
doc — one ingest pipeline, one place it can drift.

Every item is chunked (`app/ingestion/chunking.py`'s parent-child, sliding-
window strategy) and embedded the way `hybrid_search` expects (dense+sparse,
through the `Embedder` and `DocumentWriter` ports — the same
shape `add_note`/`remember` store), so ingested content shares the same
retrieval path as everything else.

Every item is stamped with `tenant`/`principal` from a `SecurityCtx` and
refused without one — ownerless content is never ingested as tenant-less/
public (mirrors `app/core/security.py`'s fail-closed discipline).
"""
import asyncio
import hashlib
import html.parser
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from app.core import metrics
from app.core.security import SecurityCtx, valid_ctx
from app.core.url_safety import UnsafeURLError, linkable_url
from app.core.url_safety import assert_safe_url_async as _assert_safe_url_impl
from app.ingestion.chunking import CHUNKING_VERSION, chunk_text
from app.ports.outbound.retrieval import (
    EMBED_BATCH_SIZE,
    DocumentPoint,
    answer_cache,
    document_writer,
    embedder,
)
from app.ports.outbound.web import PageFetchFailedError, page_fetcher

logger = logging.getLogger(__name__)

_ALLOWED_FILE_SUFFIXES = {".txt", ".md"}
_MAX_URL_BYTES = 2_000_000  # 2 MB — bounded fetch size, part of the SSRF/DoS guard
_MAX_TITLE_CHARS = 200  # a page's own <title> is untrusted and shows under every answer that cites it

# Fixed, arbitrary namespace for uuid5's content-addressed point ids below —
# any constant works (uuid5 only needs SOME namespace to combine with the
# name), it just has to never change once chosen, or every already-ingested
# point's id would silently shift out from under it.
_POINT_ID_NAMESPACE = uuid.UUID("6f0d6b1e-6d0f-4b6e-9f0a-7e9c1a2b3c4d")


def _content_point_id(tenant: str, source: str, index: int, text: str, ingest_id: str | None = None) -> str:
    """A point id derived entirely from WHAT is being written, not a random
    draw — re-ingesting byte-identical content (a retried/reclaimed job, or
    a client's double-submitted upload) always recomputes the exact same
    id at the exact same position, so `DocumentWriter.upsert`'s upsert-by-id
    semantics silently overwrite the earlier write instead of duplicating
    it. `index` (this chunk's position in the document) is included
    alongside a hash of `text` itself: position alone would already be
    stable across an identical re-ingest, but folding the content in too
    means a chunking-algorithm change that shifts what lands at the same
    position gets a fresh id instead of silently overwriting a mismatched
    older chunk. `tenant` is included so two tenants who happen to upload
    identical content never collide onto the same point — this ISN'T a
    correctness boundary Qdrant itself enforces (payload-filtered, not a
    separate collection per tenant), so the id space must keep it apart on
    its own.

    `ingest_id`, for an ingest that REPLACES its source, is folded in too, so
    two ingests of one source never share an id: with identical chunks in
    both, a shared id would let one ingest overwrite the other's version stamp
    and the older one's cleanup delete chunks the newer one still needs. The
    same ingest repeated (a reclaimed job keeps its id) still lands on the
    same ids. Without it the ids are what they always were.
    """
    digest = hashlib.sha256(text.encode()).hexdigest()
    key = f"{tenant}|{source}|{index}|{digest}" if ingest_id is None else f"{tenant}|{source}|{index}|{digest}|{ingest_id}"
    return uuid.uuid5(_POINT_ID_NAMESPACE, key).hex


def upload_source(filename: str) -> str:
    """The `source` an uploaded file's chunks carry. One definition for the worker that writes them and the route that deletes them, so the two cannot disagree
    about which chunks a file name means (the route derives its target from the name, never from a caller-supplied source: Principle III)."""
    return f"upload:{filename}"


class IngestRefusedError(Exception):
    """A refused ingest (bad ctx, disallowed file type, SSRF-blocked URL,
    fetch too large, ...) — expected and caller-facing, not a bug. Every
    raise site also records `agent_ingest_refused_total{reason=...}`
    (app/core/metrics.py)."""


async def sparse_vectors_or_none(
    texts: list[str],
) -> Sequence[tuple[list[int], list[float]] | None] | None:
    """Best-effort sparse leg for a WHOLE document at once — same
    degrade-not-fail shape as `app/agent/tools/builtin.py`'s add_note/remember
    helper: a BM25 hiccup costs the document's sparse recall (still
    findable dense-only), not the whole ingest.

    `embed_sparse_batch` is local ONNX/CPU compute, dispatched via
    `asyncio.to_thread` — a bare sync call here would block every OTHER
    in-flight job's I/O on this worker's event loop for the whole batch
    (same reasoning `ingest_worker.py`'s own docstring already gives for
    offloading download/extraction).

    Returns `Sequence` rather than `list` so `embed_sparse_batch`'s
    `list[tuple[...]]` can be returned as-is on success — `list` is
    invariant (mypy can't treat `list[X]` as `list[X | None]`), `Sequence`
    is covariant; the one caller only reads this by index."""
    try:
        return await asyncio.to_thread(embedder.get().embed_sparse_batch, texts)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "sparse embedding unavailable for this ingest; writing dense-only",
            extra={"error_class": type(exc).__name__, "chunk_count": len(texts)},
        )
        return None


async def ingest_text(
    text: str,
    title: str,
    ctx: SecurityCtx | None,
    source: str = "text",
    topic: str | None = None,
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    *,
    ingest_id: str | None = None,
    queued_at: float | None = None,
    source_url: str | None = None,
    domains: Sequence[str] | None = None,
) -> int:
    """Chunk, embed and upsert `text` as one or more Qdrant points: the shared core every `ingest_*` entry point
    funnels through. Returns the number of child chunks written (0 for blank text).

    `ingest_id` says "`source` names ONE document, and this ingest is its newest version": the chunks are written under this id, and once they are
    all written the same source's chunks from OLDER ingests are removed, so an edited document that is uploaded again stops answering with its old
    text (PRODUCTION_REVIEW.md R18). `queued_at` (epoch seconds, default now) orders versions: the upload worker passes when the job was queued, so a
    job retried after a crash is not newer than an upload made after it. Not given, the ingest only adds (what `scripts/tools/seed.py` needs: many
    documents under the one source `sample_docs`). The removal runs only after the upsert succeeded, so a failed re-ingest leaves the old version
    serving; a failure of the removal itself is counted and logged, not raised, because the new version is already live.

    Sparse vectors are computed in one batched call for the whole document (local ONNX, ~0.5s for 5700
    chunks). Dense vectors, the real bottleneck (an HTTP round trip per batch), are embedded
    `EMBED_BATCH_SIZE` chunks at a time, which gives a per-batch checkpoint for progress (~28 for 5700 chunks
    instead of one all-or-nothing wait). The ~10x wall-clock win (13min -> 75s on a real 5700-chunk doc) comes
    from batching itself (`embed_documents`), not from this splitting.

    `source_url`, if given, is where a person can read the original: a citation of any of these chunks links to it. It is kept only if it is a
    plain http(s) address (`linkable_url`). `source` stays the document's identity (what a re-upload replaces), whatever the link.

    `on_progress(chunks_embedded, chunks_total)`, if given, is awaited after each dense batch (the upload UI's
    progress bar, via `ingest_worker.py`) and never called for 0 chunks. It is a plain `async def`, awaited
    directly, since this function and `Embedder`/`DocumentWriter` all run on the caller's event
    loop.

    Safe to call twice with byte-identical `text`/`source`/`ctx` (and the same `ingest_id`, if one is given): every point id is derived from that
    content (`_content_point_id`), so a repeat (a retried ingest job) upserts onto the SAME ids instead of duplicating. That is what lets
    `ingest_worker.py`'s reclaim loop auto-retry a crashed job instead of only dead-lettering it. A double-submitted upload is two jobs, so two
    `ingest_id`s: both write, and the older one's chunks are then removed (the newer one's never are).
    """
    if not valid_ctx(ctx):
        metrics.agent_ingest_refused_total.labels(reason="no_ctx").inc()
        raise IngestRefusedError("a valid tenant+principal ctx is required to ingest content")

    parents = chunk_text(text)
    if not parents:
        return 0

    child_texts = [child_text for parent in parents for child_text in parent.children]
    total = len(child_texts)
    # Counts and milliseconds only: the job's own line says which document, and a URL source can carry a query (RUNTIME_PATTERNS.md 112).
    logger.info("ingest_chunked", extra={"parents": len(parents), "chunks": total})
    embedding_started = time.monotonic()
    sparse_vectors = await sparse_vectors_or_none(child_texts)

    dense_vectors: list[list[float]] = []
    for start in range(0, total, EMBED_BATCH_SIZE):
        dense_vectors.extend(await embedder.get().embed_documents(child_texts[start : start + EMBED_BATCH_SIZE]))
        if on_progress is not None:
            await on_progress(len(dense_vectors), total)
    logger.info(
        "ingest_embedded",
        extra={"chunks": total, "sparse": sparse_vectors is not None, "duration_ms": int((time.monotonic() - embedding_started) * 1000)},
    )

    version = (queued_at if queued_at is not None else time.time()) if ingest_id is not None else None
    link = linkable_url(source_url)
    points = []
    i = 0
    for parent in parents:
        for child_text in parent.children:
            payload: dict[str, object] = {
                "text": child_text,
                "parent_id": parent.parent_id,
                "parent_text": parent.text,
                "title": title,
                "source": source,
                "ingested_by": ctx["principal"],
                "kind": "document",
                "tenant": ctx["tenant"],
                # How the text was cut. A re-embed keeps the chunks as they are, so after a chunking change this is what says which
                # documents still need ingesting again; it cannot be added afterwards.
                "chunking": CHUNKING_VERSION,
            }
            if link:
                payload["source_url"] = link
            if topic:
                payload["topic"] = topic
            if domains:
                # Which domains read this document (pattern 171). Absent means untagged: staff domains read it, a customer-facing one never does.
                payload["domains"] = sorted(set(domains))
            if ingest_id is not None:
                payload["ingest_id"] = ingest_id
                payload["ingested_at"] = version
            points.append(
                DocumentPoint(
                    point_id=_content_point_id(ctx["tenant"], source, i, child_text, ingest_id),
                    dense_vector=dense_vectors[i],
                    payload=payload,
                    sparse_vector=sparse_vectors[i] if sparse_vectors is not None else None,
                )
            )
            i += 1

    store_started = time.monotonic()
    await document_writer.get().upsert(points)
    logger.info("ingest_stored", extra={"points": len(points), "duration_ms": int((time.monotonic() - store_started) * 1000)})
    if version is not None:
        await _remove_older_versions(ctx["tenant"], source, version)
    await answer_cache.get().knowledge_changed(ctx["tenant"])
    metrics.agent_ingest_total.labels(source=source.split(":")[0]).inc()
    return len(points)


async def _remove_older_versions(tenant: str, source: str, version: float) -> None:
    """Best effort, after the new version is fully written: the old chunks still answer until this runs, and the next ingest of the source retries it."""
    try:
        removed = await document_writer.get().delete_older_versions(tenant=tenant, source=source, version=version)
    except Exception as exc:  # noqa: BLE001 - the new version is already live; a stuck cleanup must not fail the job that wrote it
        metrics.agent_ingest_cleanup_failed_total.inc()
        logger.warning(
            "ingest_cleanup_failed",
            extra={"ingest_source": source.split(":")[0], "error_class": type(exc).__name__},
        )
        return
    if removed:
        logger.info("ingest_replaced_older_version", extra={"ingest_source": source.split(":")[0], "chunks_removed": removed})


async def ingest_file(path: str, ctx: SecurityCtx | None, topic: str | None = None) -> int:
    """`.txt`/`.md` only, by design — broader formats need a real extraction
    library each (see `app/ingestion/extractors.py`); the pipeline below is
    format-agnostic, so a new format just needs its own `ingest_*` front
    end producing plain text for `ingest_text`."""
    p = Path(path)
    if p.suffix.lower() not in _ALLOWED_FILE_SUFFIXES:
        metrics.agent_ingest_refused_total.labels(reason="bad_file_type").inc()
        raise IngestRefusedError(
            f"unsupported file type {p.suffix!r} — only {sorted(_ALLOWED_FILE_SUFFIXES)} are supported"
        )
    # Off the loop: an upload-sized read inline would stall every other coroutine in the process while it lasts.
    text = await asyncio.to_thread(p.read_text, encoding="utf-8", errors="replace")
    return await ingest_text(text, title=p.stem, ctx=ctx, source=f"file:{p.name}", topic=topic, ingest_id=uuid.uuid4().hex)


class _TextExtractor(html.parser.HTMLParser):
    """Minimal, dependency-free HTML→text (stdlib only — no BeautifulSoup):
    collects text nodes, skipping `<script>`/`<style>` content, and keeps
    the page's own `<title>` for its citations. Not a full HTML-to-Markdown
    converter — just enough to strip markup before chunking/embedding."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: list[str] = []
        self._title_parts: list[str] = []
        self._in_title = False
        self._title_seen = False
        self._svg_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip_depth += 1
        elif tag == "svg":
            self._svg_depth += 1
        elif tag == "title" and not self._title_seen and not self._svg_depth:  # an inline SVG's <title> names an icon, not the page
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "svg" and self._svg_depth:
            self._svg_depth -= 1
        elif tag == "title" and self._in_title:
            self._in_title = False
            self._title_seen = True

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        if not self._skip_depth and data.strip():
            self._chunks.append(data.strip())

    def text(self) -> str:
        return "\n\n".join(self._chunks)

    def title(self) -> str:
        return " ".join("".join(self._title_parts).split())[:_MAX_TITLE_CHARS]


async def _assert_safe_url(url: str) -> None:
    """SSRF guard — the actual check lives in `app/core/url_safety.py`,
    shared with `app/adapters/outbound/crawl4ai/web_crawler.py`'s render path. This wrapper
    just translates `UnsafeURLError` into this module's `IngestRefusedError` and
    records the refusal metric; see `url_safety.py` for the disclosed
    DNS-rebinding gap. Async because the name lookup must not block the event
    loop this runs on."""
    try:
        await _assert_safe_url_impl(url)
    except UnsafeURLError as exc:
        metrics.agent_ingest_refused_total.labels(reason="ssrf_blocked").inc()
        raise IngestRefusedError(str(exc)) from exc


async def ingest_url(url: str, ctx: SecurityCtx | None, topic: str | None = None) -> int:
    """Fetch `url` (SSRF-guarded — see `_assert_safe_url`), strip HTML if
    present, and ingest the result. `follow_redirects=False`: a validated
    URL that redirects to an unvalidated one would otherwise reintroduce
    the exact SSRF surface the guard exists to close."""
    await _assert_safe_url(url)
    try:
        page = await page_fetcher.get().fetch(url, max_bytes=_MAX_URL_BYTES)
    except PageFetchFailedError as exc:
        metrics.agent_ingest_refused_total.labels(reason="fetch_failed").inc()
        raise IngestRefusedError(f"fetch failed: {exc}") from exc

    if page.status_code >= 400:
        metrics.agent_ingest_refused_total.labels(reason="fetch_failed").inc()
        raise IngestRefusedError(f"fetch failed with status {page.status_code}")
    if page.size > _MAX_URL_BYTES:
        metrics.agent_ingest_refused_total.labels(reason="too_large").inc()
        raise IngestRefusedError(f"response exceeds the {_MAX_URL_BYTES}-byte fetch limit")

    title = url
    if "html" in page.content_type:
        extractor = _TextExtractor()
        extractor.feed(page.text)
        text = extractor.text()
        title = extractor.title() or url
    else:
        text = page.text

    return await ingest_text(text, title=title, ctx=ctx, source=f"url:{url}", topic=topic, ingest_id=uuid.uuid4().hex, source_url=url)
