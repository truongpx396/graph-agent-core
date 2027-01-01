"""The answer cache's thread scoping against a REAL Redis Stack (GRAPH_PATTERNS.md pattern 22, PRODUCTION_REVIEW.md R33).

tests/adapters/outbound/redis/test_semantic_cache_threads.py pins the query STRING. What it cannot prove is how RediSearch reads it: that `@thread:{...}`
keeps an entry written for one conversation away from another, that entries of questions after the first are in an index of their own and never returned
to a first-question lookup, and that a thread id with punctuation still finds its own entries. Third-party behaviour (Constitution Principle VII).

Self-provisioned via `tests/containers.py::ensure_redis()` (skips cleanly without Docker). Entries are scoped by a per-test unique tenant rather than
`flushall()`: the container is shared across tests and xdist workers.
"""
import asyncio
import hashlib
import uuid

import pytest

from app.adapters.outbound.embeddings.embedding_identity import EmbeddingIdentity
from app.adapters.outbound.redis import semantic_cache
from app.ports.outbound.retrieval import CacheScope
from tests.containers import ensure_redis

pytestmark = pytest.mark.integration

QUESTION = "What is a LangGraph checkpointer?"
CITED = [{"marker": "[1]", "text": "a checkpointer persists state"}]


async def _fake_embed_text(text: str) -> list[float]:
    """Deterministic and network-free: same text, same vector. Isolation here is enforced by the TAG filters regardless of the vector's values."""
    return [b / 255.0 for b in hashlib.sha256(text.encode()).digest()]


async def _fake_identity():
    return EmbeddingIdentity("embed", "test/fake-sha256", 32, "", "", "")


@pytest.fixture
def tenant(monkeypatch):
    info = ensure_redis()
    monkeypatch.setattr(semantic_cache, "SEMANTIC_CACHE_REDIS_URL", info["redis_url"])
    monkeypatch.setattr(semantic_cache, "_client", None)
    monkeypatch.setattr(semantic_cache, "_ready_indexes", set())
    monkeypatch.setattr(semantic_cache, "embed_query", _fake_embed_text)
    monkeypatch.setattr(semantic_cache.embedding_identity, "current_identity", _fake_identity)
    return f"acme-{uuid.uuid4().hex[:8]}"


def _ctx(tenant, principal="p"):
    return {"tenant": tenant, "principal": principal, "claims": {}}


def _later(thread):
    return CacheScope(thread=thread, later=True)


async def test_a_grounded_first_question_is_found_again_in_its_own_thread_and_in_no_other(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "an answer", CITED, domain="ecorp", scope=CacheScope(thread="thread-a"))

    assert (await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp"))[0] == "an answer", "control: the person-wide entry"
    assert (await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-a")))[0] == "an answer"
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-b")) is None


async def test_an_ungrounded_first_question_leaves_no_copy_in_its_thread(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "an answer", [], domain="ecorp", scope=CacheScope(thread="thread-a"))

    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp") is not None, "control: it is still a first-question entry"
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-a")) is None


async def test_a_later_answer_stays_in_its_thread_and_a_first_question_lookup_never_sees_it(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "a later answer", CITED, domain="ecorp", scope=_later("thread-a"))

    assert (await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-a")))[0] == "a later answer", "control"
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-b")) is None
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp") is None, "an entry of one conversation is never a person-wide one"


async def test_a_later_answer_that_cited_nothing_is_not_kept(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "a general answer", [], domain="ecorp", scope=_later("thread-a"))

    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("thread-a")) is None


async def test_a_later_question_with_no_thread_is_neither_answered_nor_stored(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "an answer", CITED, domain="ecorp", scope=CacheScope(thread=None, later=True))

    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=CacheScope(thread=None, later=True)) is None
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp") is None, "and it did not become a person-wide entry"


async def test_a_thread_entry_is_still_scoped_to_its_person_and_its_domain(tenant):
    await semantic_cache.set(_ctx(tenant, "alice"), QUESTION, "alice's", CITED, domain="ecorp", scope=_later("thread-a"))

    assert (await semantic_cache.get(_ctx(tenant, "alice"), QUESTION, domain="ecorp", scope=_later("thread-a")))[0] == "alice's", "control"
    assert await semantic_cache.get(_ctx(tenant, "bob"), QUESTION, domain="ecorp", scope=_later("thread-a")) is None
    assert await semantic_cache.get(_ctx(tenant, "alice"), QUESTION, domain="sales", scope=_later("thread-a")) is None


async def test_a_thread_id_containing_the_or_operator_cannot_read_another_threads_entries(tenant):
    """The tag escape that protects tenant and principal (pattern 22) protects the thread too: `a|b` must not mean "a or b"."""
    await semantic_cache.set(_ctx(tenant), QUESTION, "b's answer", CITED, domain="ecorp", scope=_later("b"))

    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("b")) is not None, "control"
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later("a|b")) is None


# A fixed UUID, not `uuid4()`: a test id built at collection time differs between xdist workers and pytest refuses to run ("Different tests were collected").
@pytest.mark.parametrize("thread", ["3f2b8c1e-9d4a-4e7b-8a56-1c0d2e9f7a43", "o'neil", "a|b", "back\\slash", "a b", "x/y?z", "plus+minus-dot."])
async def test_a_thread_id_with_punctuation_still_finds_its_own_entry(tenant, thread):
    """The escape must round-trip: a value stored raw has to match the query built from it (a session id is a UUID with hyphens in practice)."""
    await semantic_cache.set(_ctx(tenant), QUESTION, "mine", CITED, domain="ecorp", scope=_later(thread))

    hit = await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=_later(thread))

    assert hit is not None and hit[0] == "mine"


async def test_a_thread_entry_is_written_with_its_expiry_in_one_step(tenant):
    await semantic_cache.set(_ctx(tenant), QUESTION, "an answer", CITED, domain="ecorp", scope=CacheScope(thread="thread-a"))

    client = semantic_cache._get_client()
    keys = [key async for key in client.scan_iter(match="semcache_thread:v2:*")]
    mine = [key for key in keys if (await client.json().get(key)).get("tenant") == tenant]

    assert len(mine) == 1
    assert 0 < await client.ttl(mine[0]) <= semantic_cache.SEMANTIC_CACHE_TTL_SECONDS
    assert (await client.json().get(mine[0]))["thread"] == "thread-a"


@pytest.mark.parametrize("scope", [None, _later("thread-a")])
async def test_an_answer_from_before_the_tenants_documents_changed_is_not_served_and_one_from_after_is(tenant, monkeypatch, scope):
    monkeypatch.setattr(semantic_cache, "_TURN_SECONDS", 0.0)
    other = f"{tenant}-other"
    for name in (tenant, other):
        await semantic_cache.set(_ctx(name), QUESTION, "the old answer", CITED, domain="ecorp", scope=scope)
    assert (await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=scope))[0] == "the old answer", "control"

    await semantic_cache.knowledge_changed(tenant)
    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=scope) is None
    assert await semantic_cache.get(_ctx(other), QUESTION, domain="ecorp", scope=scope) is not None, "another tenant's documents did not change"

    await asyncio.sleep(0.01)
    await semantic_cache.set(_ctx(tenant), QUESTION, "the new answer", CITED, domain="ecorp", scope=scope)
    assert (await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp", scope=scope))[0] == "the new answer", "found behind the old one, which is as near"


async def test_an_answer_stored_just_after_a_change_may_come_from_a_search_before_it(tenant):
    await semantic_cache.knowledge_changed(tenant)
    await semantic_cache.set(_ctx(tenant), QUESTION, "made while it changed", CITED, domain="ecorp")

    assert await semantic_cache.get(_ctx(tenant), QUESTION, domain="ecorp") is None


async def test_the_note_of_a_change_outlives_every_answer_it_rules_out(tenant):
    await semantic_cache.knowledge_changed(tenant)

    assert await semantic_cache._get_client().ttl(f"semcache_changed:{tenant}") > semantic_cache.SEMANTIC_CACHE_TTL_SECONDS
