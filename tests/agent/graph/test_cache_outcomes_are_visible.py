"""What the answer cache did with a turn is named in the trace and counted (pattern 22, PRODUCTION_REVIEW.md R33).

Found in a Langfuse trace: "What is a LangGraph checkpointer?" asked twice in one thread, seven minutes apart, did not hit the cache. The cache was
working as built: it read and wrote only a conversation's FIRST question, so the second ask was skipped by rule. But the skip was invisible. The node's
trace output was `{}` for a skip and for a miss alike, and `agent_semantic_cache_total` had no skip at all, so it looked like a cache that did not work.

Now each node says what it did (`State.cache_lookup`, `State.cache_write`: names in the node's trace output), and each deliberate skip is counted in
`agent_semantic_cache_skipped_total{op, reason}`, apart from `agent_semantic_cache_total` so that hit / (hit + miss) stays a rate over lookups that
were allowed to hit.

The replay below runs the real graph with a cache that behaves as the Redis adapter does (tests/integration/test_semantic_cache_threads_real_redis.py
holds the adapter to it): the same question asked again in its own thread now hits, a short message in it is skipped, and another thread cannot see it.
"""
from itertools import cycle

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph.build import GraphDeps
from app.agent.graph.cache import (
    make_graph_node_check_semantic_cache,
    make_graph_node_write_semantic_cache,
)
from app.agent.graph.core import graph_node_validate_input
from app.core import metrics
from tests.agent.fakes import cfg
from tests.conftest import TEST_CTX
from tests.conftest import metric_value as _count
from tests.ecorp import build_graph

QUESTION = "What is a LangGraph checkpointer?"
ANSWER = "A checkpointer persists a snapshot of the graph's state at every step, grouped into threads, which is what gives an agent memory across turns [1]."
SOURCE = {"marker": "[1]", "doc_id": "d1", "title": "LangGraph: Persistence", "text": "A checkpointer persists a snapshot of the graph's state.", "score": 0.9}
CAPS = {"search_docs": "read_only", "remember": "mutating"}


def _skips(op, reason):
    return _count(metrics.agent_semantic_cache_skipped_total, op=op, reason=reason)


def _all_skips():
    reasons = ("later_turns_off", "no_thread", "too_short", "points_back", "ungrounded", "acted", "read_only")
    return sum(_skips(op, reason) for op in ("lookup", "write") for reason in reasons)


class _ThreadAwareCache:
    """The adapter's rules over two dicts: first questions are person-wide, and only a grounded answer is also kept under its thread."""

    def __init__(self):
        self.first: dict[str, tuple[str, list]] = {}
        self.thread: dict[tuple[str, str], tuple[str, list]] = {}

    async def get(self, ctx, query, scope=None):
        if scope is not None and scope.later:
            return self.thread.get((scope.thread, query))
        return self.first.get(query)

    async def set(self, ctx, query, answer, citations, scope=None):
        if scope is not None and scope.later:
            if citations:
                self.thread[(scope.thread, query)] = (answer, citations)
            return
        self.first[query] = (answer, citations)
        if scope is not None and scope.thread and citations:
            self.thread[(scope.thread, query)] = (answer, citations)


async def _grounded_graph(cache):
    async def search(query, ctx):
        return "[1] " + SOURCE["text"], [SOURCE]

    llm = GenericFakeChatModel(messages=cycle([AIMessage(content=ANSWER)]))  # every turn that reaches the model answers with a cited sentence
    return build_graph(GraphDeps(llm=llm, search_docs=search, cache_get=cache.get, cache_set=cache.set))


async def _ask(graph, thread, text=QUESTION):
    return await graph.ainvoke({"messages": [HumanMessage(content=text)]}, config=cfg(thread))


async def test_the_same_question_again_in_its_thread_hits_and_a_short_message_does_not_and_another_thread_cannot_see_it():
    """The trace this came from, against the real graph."""
    cache = _ThreadAwareCache()
    graph = await _grounded_graph(cache)

    first = await _ask(graph, "thread-a")
    assert (first["cache_lookup"], first["cache_write"]) == ("miss", "stored")

    again = await _ask(graph, "thread-a")  # the second message of the thread: a later question that stands on its own
    assert again["cache_hit"] is True and again["cache_lookup"] == "hit"
    assert again["cache_write"] is None  # served from the cache: nothing new to store

    short_lookups, short_writes = _skips("lookup", "too_short"), _skips("write", "too_short")
    yes = await _ask(graph, "thread-a", "yes")
    assert (yes["cache_lookup"], yes["cache_write"]) == ("skipped_too_short", "skipped_too_short")
    assert (_skips("lookup", "too_short"), _skips("write", "too_short")) == (short_lookups + 1, short_writes + 1)

    elsewhere = await _ask(graph, "thread-c", "Hello there, I have a question about persistence.")  # its own first question: a different text, a miss
    assert elsewhere["cache_lookup"] == "miss"
    other_thread_later = await _ask(graph, "thread-c")  # a later question there: thread-a's entry is not thread-c's
    assert other_thread_later["cache_lookup"] == "miss" and other_thread_later["cache_hit"] is False

    new_conversation = await _ask(graph, "thread-b")  # a first question again, a different thread: the person-wide entry answers it
    assert new_conversation["cache_hit"] is True and new_conversation["cache_lookup"] == "hit"


async def test_a_hit_and_a_miss_are_not_skips():
    """The hit rate's denominator: a lookup that was allowed to hit is counted by the adapter, never as a skip."""
    cache = _ThreadAwareCache()
    check = make_graph_node_check_semantic_cache(cache.get)
    state = {"messages": [HumanMessage(content=QUESTION)], "ctx": TEST_CTX}
    before = _all_skips()

    assert await check(state) == {"cache_lookup": "miss"}
    cache.first[QUESTION] = (ANSWER, [])
    assert (await check(state))["cache_lookup"] == "hit"

    assert _all_skips() == before


async def test_a_turn_that_acted_is_counted_as_skipped_with_its_own_reason():
    cache = _ThreadAwareCache()
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)
    acted = {
        "messages": [
            HumanMessage(content="Remember I like short answers."),
            AIMessage(content="", tool_calls=[{"name": "remember", "args": {}, "id": "c1"}]),
            AIMessage(content="Remembered."),
        ],
        "ctx": TEST_CTX,
    }
    before = _skips("write", "acted")

    assert await write(acted) == {"cache_write": "skipped_acted"}

    assert _skips("write", "acted") == before + 1 and cache.first == {} and cache.thread == {}


async def test_a_read_only_turn_is_counted_as_skipped_with_its_own_reason():
    cache = _ThreadAwareCache()
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)
    before = _skips("write", "read_only")

    state = {"messages": [HumanMessage(content=QUESTION), AIMessage(content="I can't do that in read-only mode.")], "ctx": TEST_CTX, "read_only": True}

    assert await write(state) == {"cache_write": "skipped_read_only"}
    assert _skips("write", "read_only") == before + 1 and cache.first == {} and cache.thread == {}


async def test_with_the_cache_off_nothing_is_reported_or_counted():
    """Off is a setting, not a decision per turn: no name in the trace and no skip counted for it."""
    cache = _ThreadAwareCache()
    check = make_graph_node_check_semantic_cache(cache.get, enabled=False)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS, enabled=False)
    later_turn = {"messages": [HumanMessage(content=QUESTION), AIMessage(content=ANSWER), HumanMessage(content=QUESTION)], "ctx": TEST_CTX}
    before = _all_skips()

    assert await check(later_turn) == {} and await write(later_turn) == {}

    assert _all_skips() == before


async def test_a_state_with_no_question_is_neither_a_miss_nor_a_skip():
    """No human message means nothing to look up or store under."""
    cache = _ThreadAwareCache()
    check = make_graph_node_check_semantic_cache(cache.get)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)
    state = {"messages": [AIMessage(content=ANSWER)], "ctx": TEST_CTX}
    before = _all_skips()

    assert await check(state) == {} and await write(state) == {}

    assert _all_skips() == before and cache.first == {} and cache.thread == {}


def test_a_new_turn_forgets_the_last_turns_cache_outcome():
    """`validate_input` resets both names each turn: a turn that never reaches the cache (a refusal) must not show the last turn's."""
    state = {"messages": [HumanMessage(content=QUESTION)], "cache_lookup": "hit", "cache_write": "stored"}

    updates = graph_node_validate_input(state, {"configurable": {"ctx": TEST_CTX}})

    assert updates["cache_lookup"] is None and updates["cache_write"] is None
