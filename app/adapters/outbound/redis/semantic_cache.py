"""Tenant+principal-scoped semantic cache backed by Redis Stack (RediSearch
vector KNN over JSON documents) — not plain Redis, which has no vector
search.

Keyed by *meaning*, not exact text: `get` embeds the query with the same
dense model used for Qdrant retrieval (one embedding space, no drift
between documents and cache lookups) and does a cosine-KNN search
restricted to this ctx's tenant+principal — same pre-filter discipline as
`app/core/security.py`'s `Policy.lower()`, since a cache can leak across
tenants if isolation is a Python post-filter instead of a server-side
predicate.

Graceful degradation, always: Redis unreachable, index missing, or an
embedding call failing all fall through to a cache miss (`get`) or a
swallowed no-op (`set`) — never a correctness dependency. Every outcome
(hit/miss/error, by scope) is recorded via `agent_semantic_cache_total`
(`app/core/metrics.py`).

Two kinds of entry (`CacheScope`, `app/ports/outbound/retrieval.py`): a conversation's first question, looked up among that person's first questions of
every thread; and a grounded answer to a later question, written and read only inside its own thread.
"""
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
import redis.asyncio as redis
from redis.commands.search.field import (
    NumericField,
    TagField,
    TextField,
    VectorField,
)
from redis.commands.search.index_definition import IndexDefinition, IndexType
from redis.commands.search.query import Query

from app.adapters.outbound.embeddings import embedding_identity
from app.adapters.outbound.embeddings.embeddings import embed_query
from app.core import metrics
from app.core.config import (
    SEMANTIC_CACHE_REDIS_URL,
    SEMANTIC_CACHE_SIMILARITY_THRESHOLD,
    SEMANTIC_CACHE_TTL_SECONDS,
    settings,
)
from app.core.security import SecurityCtx
from app.ports.outbound.retrieval import CacheScope

logger = logging.getLogger(__name__)

# The index and the keys are NAMED AFTER THE EMBEDDING IDENTITY (app/adapters/outbound/embeddings/embedding_identity.py). A cached entry holds a vector, and
# a vector from a different model, dimension or prefix scheme must never be compared with a new question: it would hit on nonsense
# (the very failure the identity guard exists for) or, if the dimension changed, make the index unusable. A new identity therefore gets
# a fresh, correctly sized index and a fresh key prefix, and the old entries are simply never read; they expire through
# SEMANTIC_CACHE_TTL_SECONDS like any entry, so no flush is needed when the embedding settings change.
#
# Operator note: a deployment from before this keeps its old `idx:semantic_cache` index (prefix `cache:`), which also matches the new
# keys. That is harmless (it just indexes them too, or fails to for a different dimension) and `FT.DROPINDEX idx:semantic_cache`
# removes it; it is not dropped automatically because an older process still running during a rolling deploy searches it.
#
# The same applies to the schema's own version (`v2`: entries carry the domain they were written for; `v3`: and when they were written). A new index
# name is how a schema changes without a flush or a failing `FT.CREATE` against the old one: entries of an older version are never read again and expire.
INDEX_PREFIX = "idx:semantic_cache:v3:"
KEY_PREFIX = "cache:v3:"
# A question AFTER the first lives in an index of its own, never among the first questions: those are looked up across every thread of a person, and an
# entry written for one thread (a "yes", a "more detail please") must not be found by another (R33). Its own index also leaves the first-question
# entries and their lookups exactly as they were. The key prefix does not start with `cache:`, so the legacy index above does not pick these up.
THREAD_INDEX_PREFIX = "idx:semantic_cache_thread:v2:"
THREAD_KEY_PREFIX = "semcache_thread:v2:"
# When a tenant's documents or knowledge pages last changed. An answer written before that may repeat what was just replaced or taken down. The turn that
# wrote it may have searched before the change and finished after it, so an answer counts only once a whole turn's time has passed since the change
# (which covers the small difference between two machines' clocks too).
CHANGED_KEY_PREFIX = "semcache_changed:"
_TURN_SECONDS = float(settings.request_timeout_seconds)
# COSINE distance (RediSearch) is 1 - cosine_similarity: 0 for identical
# vectors, up to 2 for opposite ones. A cached entry only counts as a hit
# within this much distance of the incoming query.
_MAX_DISTANCE = 1 - SEMANTIC_CACHE_SIMILARITY_THRESHOLD

_client: redis.Redis | None = None
_ready_indexes: set[str] = set()

# RediSearch TAG queries treat many characters as syntax, not literal text
# (e.g. an unescaped tenant like "other-co" raises "Syntax error... near
# other") — every tag value interpolated into a query string must be
# escaped first, same reason platform/sql_store.py never interpolates unparameterized.
#
# Escapes EVERY ASCII character that is not a letter, digit or underscore,
# rather than a list of the ones known to bite: the first version was exactly
# such a list (it grew when `other-co` failed) and it missed `|` — the OR
# operator inside a tag block, so a principal `alice|bob` built
# `@principal:{alice|bob}`, which also matches bob's cached answers — and the
# backslash that escapes. Tenant and principal are this cache's whole isolation
# boundary, so the default is "escape", with the word characters allow-listed.
# Non-ASCII letters are left alone: they tokenize as part of a word.
_TAG_ESCAPE_RE = re.compile(r"([\x00-\x2f\x3a-\x40\x5b-\x5e\x60\x7b-\x7f])")


def _escape_tag(value: str) -> str:
    return _TAG_ESCAPE_RE.sub(r"\\\1", value)


def _get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(SEMANTIC_CACHE_REDIS_URL)  # its own Redis in production (R15), the main one when unset
    return _client


@dataclass(frozen=True)
class _Namespace:
    index: str  # the RediSearch index this identity searches
    prefix: str  # the key prefix its entries are written under


def _schema(dim: int, *extra_tags: str) -> list[Any]:
    """The index's fields: the owner (tenant, person, domain), any `extra_tags`, the text a hit projects back and the vector."""
    return [
        TagField("$.tenant", as_name="tenant"),
        TagField("$.principal", as_name="principal"),
        TagField("$.domain", as_name="domain"),
        *(TagField(f"$.{tag}", as_name=tag) for tag in extra_tags),
        NumericField("$.written_at", as_name="written_at"),
        TextField("$.query", as_name="query"),
        # Declared (not just stored) so return_fields can project them back
        # on a hit — RediSearch's JSON index only returns schema fields; an
        # undeclared field silently comes back missing, not as an error.
        TextField("$.answer", as_name="answer", no_stem=True),
        TextField("$.citations", as_name="citations", no_stem=True),
        VectorField(
            "$.embedding",
            "FLAT",
            {"TYPE": "FLOAT32", "DIM": dim, "DISTANCE_METRIC": "COSINE"},
            as_name="embedding",
        ),
    ]


async def _create(client: redis.Redis, ns: _Namespace, schema: list[Any]) -> None:
    if ns.index in _ready_indexes:
        return
    try:
        await client.ft(ns.index).create_index(
            schema,
            definition=IndexDefinition(prefix=[ns.prefix], index_type=IndexType.JSON),  # type: ignore[no-untyped-call]  # redis-py ships IndexDefinition unannotated
        )
    except redis.ResponseError as exc:
        if "already exists" not in str(exc).lower():
            raise
    _ready_indexes.add(ns.index)


async def _ensure_index(client: redis.Redis) -> _Namespace:
    """The index and key prefix for the configured embedding identity, creating the index on first use (idempotent).

    The dimension comes from that identity, which comes from a real embedding call, never a constant, so this cannot drift out of sync
    with whatever embedding model is configured; the names carry the identity's hash, so a change of model, dimension or prefix scheme
    is a different index rather than an incompatible one."""
    identity = await embedding_identity.current_identity()
    digest = identity.hash8()
    ns = _Namespace(f"{INDEX_PREFIX}{digest}", f"{KEY_PREFIX}{digest}:")
    await _create(client, ns, _schema(identity.dim))
    return ns


async def _ensure_thread_index(client: redis.Redis) -> _Namespace:
    """`_ensure_index` for the entries of questions after the first: the same identity rule, and one more field, the thread an entry belongs to."""
    identity = await embedding_identity.current_identity()
    digest = identity.hash8()
    ns = _Namespace(f"{THREAD_INDEX_PREFIX}{digest}", f"{THREAD_KEY_PREFIX}{digest}:")
    await _create(client, ns, _schema(identity.dim, "thread"))
    return ns


def _label(scope: CacheScope | None) -> str:
    """The `scope` label of `agent_semantic_cache_total`: each kind of lookup has its own hit rate."""
    return "thread" if scope is not None and scope.later else "first"


def _owner(ctx: SecurityCtx, domain: str) -> str:
    """The filter every lookup starts from: tenant, person and domain, server-side (never a Python post-filter)."""
    return f"@tenant:{{{_escape_tag(ctx['tenant'])}}} @principal:{{{_escape_tag(ctx['principal'])}}} @domain:{{{_escape_tag(domain)}}}"


async def _still_true(client: redis.Redis, tenant: str) -> str:
    """The filter that leaves out answers written before the tenant's knowledge last changed, or "" when nothing changed within an entry's lifetime."""
    changed = await client.get(f"{CHANGED_KEY_PREFIX}{tenant}")
    return f" @written_at:[({float(changed) + _TURN_SECONDS:.3f} +inf]" if changed else ""


async def knowledge_changed(tenant: str) -> None:
    """Stops every answer cached for `tenant` so far from being served. Call it AFTER the search index has the new text: an answer made from the old one in
    between would otherwise count as new. One small key rather than a scan that deletes: it is written once per upload. It outlives every entry it rules
    out. Swallows a failure, like `set`: the document is changed either way, and an unreachable cache serves nothing meanwhile."""
    try:
        await _get_client().set(f"{CHANGED_KEY_PREFIX}{tenant}", f"{time.time():.3f}", ex=SEMANTIC_CACHE_TTL_SECONDS + int(_TURN_SECONDS) + 1)
    except Exception:  # see get()'s matching note
        logger.warning("the answer cache was not told that documents changed; old answers may be served until they expire", exc_info=True)
        metrics.agent_semantic_cache_total.labels(outcome="error", scope="changed").inc()


async def get(
    ctx: SecurityCtx | None, query: str, *, domain: str, scope: CacheScope | None = None
) -> tuple[str, list[dict[str, Any]]] | None:
    """Look up a near-identical past query, scoped to ctx's tenant AND
    principal (never just tenant — a cached answer can carry citations to
    that principal's own memories, so this is at least as narrow as
    `Policy.lower(ctx, "memories")`) AND `domain` (another domain has
    another prompt and other tools). Returns `(answer, citations)` on a
    hit, `None` on a miss OR any failure — a degraded cache is always a
    miss, never an exception the caller has to guard against.

    A question after the first (`scope.later`) is narrowed to its own thread (`CacheScope`); one with no thread is a miss that queries
    nothing, never an answer from another conversation.
    """
    if not ctx or not ctx.get("tenant") or not ctx.get("principal"):
        return None
    later = scope is not None and scope.later
    if scope is not None and later and not scope.thread:
        return None
    label = _label(scope)
    try:
        client = _get_client()
        ns = await (_ensure_thread_index(client) if later else _ensure_index(client))
        vector = np.array(await embed_query(query), dtype=np.float32).tobytes()
        where = _owner(ctx, domain) + await _still_true(client, ctx["tenant"])
        if scope is not None and later:
            where += f" @thread:{{{_escape_tag(cast(str, scope.thread))}}}"
        q = (
            Query(f"({where})=>[KNN 1 @embedding $vec AS dist]")
            .sort_by("dist")
            .return_fields("answer", "citations", "dist")
            .dialect(2)
        )
        result = await client.ft(ns.index).search(q, query_params={"vec": vector})
        if not result.docs or float(result.docs[0].dist) > _MAX_DISTANCE:
            metrics.agent_semantic_cache_total.labels(outcome="miss", scope=label).inc()
            return None
        doc = result.docs[0]
        metrics.agent_semantic_cache_total.labels(outcome="hit", scope=label).inc()
        return doc.answer, json.loads(doc.citations)
    except Exception:  # a cache is a latency optimization, never a correctness dependency
        logger.warning("semantic cache lookup failed; treating as a miss", exc_info=True)
        metrics.agent_semantic_cache_total.labels(outcome="error", scope=label).inc()
        return None


def _put(pipe: Any, ns: _Namespace, doc: dict[str, Any]) -> None:
    key = f"{ns.prefix}{uuid.uuid4().hex}"
    pipe.json().set(key, "$", doc)
    pipe.expire(key, SEMANTIC_CACHE_TTL_SECONDS)


async def set(
    ctx: SecurityCtx | None, query: str, answer: str, citations: list[dict[str, Any]], *, domain: str, scope: CacheScope | None = None
) -> None:
    """Best-effort write-through after a turn completes (app/agent/graph/core.py's
    write_semantic_cache node, only on the miss path — see its docstring
    for why a hit never re-writes). Swallows every failure: a cache write
    that fails must not fail the turn whose answer it's trying to cache.

    A conversation's first question is written for the person across threads, and, when it was grounded and its thread is known, once more as an
    entry of that thread: that copy is what lets the same question asked again later in the conversation hit. A later question is written only
    inside its thread, and only when grounded."""
    if not ctx or not ctx.get("tenant") or not ctx.get("principal"):
        return
    later = scope is not None and scope.later
    if scope is not None and later and not scope.thread:
        return
    if scope is not None and later and not citations:
        return  # a later question is kept only when its answer rests on passages found for it: that is the evidence it did not need the conversation
    try:
        client = _get_client()
        vector = cast(list[Any], await embed_query(query))
        entry = {
            "tenant": ctx["tenant"],
            "principal": ctx["principal"],
            "domain": domain,
            "query": query,
            "answer": answer,
            "citations": json.dumps(citations),
            "embedding": vector,
            "written_at": time.time(),
        }
        # One MULTI: a failure between a separate JSON.SET and EXPIRE left an entry that never expired (and, being a cached answer, never stopped being served).
        async with client.pipeline(transaction=True) as pipe:
            if later and scope is not None:
                _put(pipe, await _ensure_thread_index(client), {**entry, "thread": scope.thread})
            else:
                _put(pipe, await _ensure_index(client), entry)
                if scope is not None and scope.thread and citations:
                    _put(pipe, await _ensure_thread_index(client), {**entry, "thread": scope.thread})
            await pipe.execute()
    except Exception:  # see get()'s matching note
        logger.warning("semantic cache write failed; continuing without caching", exc_info=True)
        metrics.agent_semantic_cache_total.labels(outcome="error", scope=_label(scope)).inc()


_SCAN_BATCH = 500


def _owned_by(found: Any, tenant: str, domain: str) -> bool:
    """`JSON.GET key $.tenant $.domain` answers `{"$.tenant": [..], "$.domain": [..]}`, or nothing for a key that expired since the scan."""
    return isinstance(found, dict) and found.get("$.tenant") == [tenant] and found.get("$.domain") == [domain]


async def forget_domain(tenant: str, domain: str, *, dry_run: bool = False) -> int:
    """Deletes (or, with `dry_run`, counts) the answers cached for one tenant's domain, first-question and in-thread entries alike.

    Found by scanning the two key prefixes, not by searching an index: an index exists per embedding identity, and the entries of an older one are still in Redis until their
    TTL ends. A development reset needs the cache empty NOW, because a cached answer replays a step without running its tools, so the walk would no longer show the agent working.
    The owner is read from the entry itself, never from its key. Does not swallow a failure (the port says why)."""
    client = _get_client()
    owned: list[Any] = []
    for prefix in (KEY_PREFIX, THREAD_KEY_PREFIX):
        keys = [key async for key in client.scan_iter(match=f"{prefix}*", count=_SCAN_BATCH)]
        for start in range(0, len(keys), _SCAN_BATCH):
            batch = keys[start : start + _SCAN_BATCH]
            async with client.pipeline(transaction=False) as pipe:
                for key in batch:
                    pipe.json().get(key, "$.tenant", "$.domain")
                found = await pipe.execute()
            owned.extend(key for key, entry in zip(batch, found, strict=True) if _owned_by(entry, tenant, domain))
    if owned and not dry_run:
        await client.delete(*owned)
    return len(owned)


class RedisAnswerCache:
    """The `AnswerCache` adapter (`app/ports/outbound/retrieval.py`): this module's `get` and `set` behind the port, looked up at CALL time."""

    async def get(
        self, ctx: SecurityCtx | None, query: str, *, domain: str, scope: CacheScope | None = None
    ) -> tuple[str, list[dict[str, Any]]] | None:
        return await get(ctx, query, domain=domain, scope=scope)

    async def set(
        self, ctx: SecurityCtx | None, query: str, answer: str, citations: list[dict[str, Any]], *, domain: str, scope: CacheScope | None = None
    ) -> None:
        await set(ctx, query, answer, citations, domain=domain, scope=scope)

    async def knowledge_changed(self, tenant: str) -> None:
        await knowledge_changed(tenant)

    async def forget_domain(self, tenant: str, domain: str, *, dry_run: bool = False) -> int:
        return await forget_domain(tenant, domain, dry_run=dry_run)
