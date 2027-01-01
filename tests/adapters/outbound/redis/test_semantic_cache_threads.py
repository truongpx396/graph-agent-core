"""Hermetic tests for how the answer cache scopes a question AFTER the first to its own thread (pattern 22, PRODUCTION_REVIEW.md R33).

They pin the query string, which index it goes to, and the cases that must never touch Redis. How RediSearch reads that string is
tests/integration/test_semantic_cache_threads_real_redis.py.
"""
import pytest

from app.adapters.outbound.redis import semantic_cache
from app.core import metrics
from app.ports.outbound.retrieval import CacheScope
from tests.conftest import metric_value as _count

CTX = {"tenant": "acme", "principal": "alice", "claims": {}}


class _Client:
    def __init__(self):
        self.searches: list[tuple[str, str]] = []
        self.changed: dict[str, str] = {}

    def ft(self, index):
        self._index = index
        return self

    async def search(self, query, query_params=None):
        self.searches.append((self._index, query.query_string()))
        return type("Result", (), {"docs": []})()

    async def get(self, key):
        return self.changed.get(key)

    def pipeline(self, transaction=True):
        raise AssertionError("this case must not write")


@pytest.fixture
def client(monkeypatch):
    recording = _Client()

    async def first_index(_client):
        return semantic_cache._Namespace("idx:first", "cache:first:")

    async def thread_index(_client):
        return semantic_cache._Namespace("idx:thread", "semcache_thread:test:")

    async def fake_embed(_text):
        return [0.0, 0.0]

    monkeypatch.setattr(semantic_cache, "_get_client", lambda: recording)
    monkeypatch.setattr(semantic_cache, "_ensure_index", first_index)
    monkeypatch.setattr(semantic_cache, "_ensure_thread_index", thread_index)
    monkeypatch.setattr(semantic_cache, "embed_query", fake_embed)
    return recording


class TestALaterQuestionIsLookedUpInItsThreadOnly:
    async def test_it_searches_the_thread_index_filtered_to_the_thread(self, client):
        await semantic_cache.get(CTX, "what is a checkpointer?", domain="ecorp", scope=CacheScope(thread="thread-a", later=True))

        assert client.searches == [
            ("idx:thread", r"(@tenant:{acme} @principal:{alice} @domain:{ecorp} @thread:{thread\-a})=>[KNN 1 @embedding $vec AS dist]")
        ]

    async def test_a_first_question_searches_the_first_index_whatever_thread_it_carries(self, client):
        """`thread` on a first question only records where an entry came from: the lookup is person-wide, exactly as before the scope existed."""
        await semantic_cache.get(CTX, "hello", domain="ecorp")
        await semantic_cache.get(CTX, "hello", domain="ecorp", scope=CacheScope(thread="thread-a"))

        assert client.searches == [("idx:first", "(@tenant:{acme} @principal:{alice} @domain:{ecorp})=>[KNN 1 @embedding $vec AS dist]")] * 2

    async def test_a_thread_id_cannot_widen_the_filter(self, client):
        await semantic_cache.get(CTX, "hello", domain="ecorp", scope=CacheScope(thread="a}|{b", later=True))

        assert client.searches[0][1].startswith(r"(@tenant:{acme} @principal:{alice} @domain:{ecorp} @thread:{a\}\|\{b})")

    async def test_the_port_adapter_passes_the_scope_through(self, client):
        await semantic_cache.RedisAnswerCache().get(CTX, "hello", domain="ecorp", scope=CacheScope(thread="t1", later=True))

        assert client.searches[0][0] == "idx:thread"

    @pytest.mark.parametrize("thread", [None, ""])
    async def test_with_no_thread_it_is_a_miss_that_queries_nothing(self, client, thread):
        """A later question with nothing to be scoped to must never fall back to the person's first-question entries: that is the R33 bug."""
        assert await semantic_cache.get(CTX, "hello", domain="ecorp", scope=CacheScope(thread=thread, later=True)) is None
        assert client.searches == []


class TestWhatIsNeverWritten:
    @pytest.mark.parametrize(
        ("scope", "citations"),
        [
            (CacheScope(thread=None, later=True), [{"marker": "[1]"}]),  # nothing to be scoped to
            (CacheScope(thread="", later=True), [{"marker": "[1]"}]),
            (CacheScope(thread="thread-a", later=True), []),  # nothing found for it: no evidence it did not need the conversation
        ],
        ids=["no-thread", "empty-thread", "ungrounded"],
    )
    async def test_these_later_answers_never_reach_redis(self, client, scope, citations):
        await semantic_cache.set(CTX, "hello there friend", "an answer", citations, domain="ecorp", scope=scope)  # the client raises if it is asked to write


class TestEachScopeHasItsOwnHitRate:
    async def test_a_miss_is_counted_under_the_scope_it_was_looked_up_in(self, client):
        first, thread = (_count(metrics.agent_semantic_cache_total, outcome="miss", scope=s) for s in ("first", "thread"))

        await semantic_cache.get(CTX, "hello", domain="ecorp")
        await semantic_cache.get(CTX, "hello", domain="ecorp", scope=CacheScope(thread="t", later=True))

        assert _count(metrics.agent_semantic_cache_total, outcome="miss", scope="first") == first + 1
        assert _count(metrics.agent_semantic_cache_total, outcome="miss", scope="thread") == thread + 1


class TestAnAnswerFromBeforeAChangeIsNotServed:
    @pytest.mark.parametrize("scope", [None, CacheScope(thread="t1", later=True)])
    async def test_both_kinds_of_lookup_ask_for_what_was_written_a_whole_turn_after_the_change(self, client, monkeypatch, scope):
        monkeypatch.setattr(semantic_cache, "_TURN_SECONDS", 60.0)
        client.changed = {"semcache_changed:acme": "1000.500", "semcache_changed:globex": "9000.000"}

        await semantic_cache.get(CTX, "what is a checkpointer?", domain="ecorp", scope=scope)

        assert "@written_at:[(1060.500 +inf]" in client.searches[0][1].split("=>")[0], "before the KNN, or the nearest old answer hides a newer one"

    async def test_a_change_that_could_not_be_noted_is_counted_and_fails_nothing(self, client):
        before = _count(metrics.agent_semantic_cache_total, outcome="error", scope="changed")

        await semantic_cache.RedisAnswerCache().knowledge_changed("acme")  # this client has no `set`

        assert _count(metrics.agent_semantic_cache_total, outcome="error", scope="changed") == before + 1
