"""A turn the answer cache skips is told apart from one it missed, in the trace and in a counter (pattern 22, PRODUCTION_REVIEW.md R33).

Found in a Langfuse trace: "What is a LangGraph checkpointer?" asked twice in one thread, seven minutes apart, did not hit the cache. The cache was
working: it reads and writes only a conversation's FIRST question (R33), so the second ask was skipped by rule. But the skip was invisible. The
node's trace output was `{}` for a skip and for a miss alike, and `agent_semantic_cache_total` had no skip at all, so a person reading the trace
saw "a cache that did not work".

Now each node says what it did (`State.cache_lookup`, `State.cache_write`: names in the node's trace output), and each deliberate skip is counted in
`agent_semantic_cache_skipped_total{op, reason}`, apart from `agent_semantic_cache_total` so that hit / (hit + miss) stays a rate over lookups that
were allowed to hit.
"""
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
ANSWER = "A checkpointer persists a snapshot of the graph's state at every step, grouped into threads, which is what gives an agent memory across turns."
CAPS = {"search_docs": "read_only", "remember": "mutating"}


def _skips(op, reason):
    return _count(metrics.agent_semantic_cache_skipped_total, op=op, reason=reason)


class _OneDictCache:
    """Read and write sides over one dict, as the real cache is for one principal."""

    def __init__(self):
        self.entries: dict[str, tuple[str, list]] = {}

    async def get(self, ctx, query):
        return self.entries.get(query)

    async def set(self, ctx, query, answer, citations):
        self.entries[query] = (answer, citations)


async def _ask(graph, thread):
    return await graph.ainvoke({"messages": [HumanMessage(content=QUESTION)]}, config=cfg(thread))


async def test_the_same_question_twice_in_a_thread_is_skipped_not_missed_and_a_new_thread_hits():
    """The trace this came from, against the real graph: miss and store, then skipped on both sides, then a hit in another conversation."""
    cache = _OneDictCache()
    graph = build_graph(GraphDeps(llm=GenericFakeChatModel(messages=iter([AIMessage(content=ANSWER)] * 2)), cache_get=cache.get, cache_set=cache.set))
    lookups, writes = _skips("lookup", "follow_up"), _skips("write", "follow_up")

    first = await _ask(graph, "thread-a")
    assert (first["cache_lookup"], first["cache_write"]) == ("miss", "stored")
    assert (_skips("lookup", "follow_up"), _skips("write", "follow_up")) == (lookups, writes)

    second = await _ask(graph, "thread-a")
    assert (second["cache_lookup"], second["cache_write"]) == ("skipped_follow_up", "skipped_follow_up")
    assert (_skips("lookup", "follow_up"), _skips("write", "follow_up")) == (lookups + 1, writes + 1)

    elsewhere = await _ask(graph, "thread-b")
    assert elsewhere["cache_hit"] is True and elsewhere["cache_lookup"] == "hit"
    assert elsewhere["cache_write"] is None  # nothing to store: it was served from the cache


async def test_a_hit_and_a_miss_are_not_skips():
    """The hit rate's denominator: a lookup that was allowed to hit is counted by the adapter, never as a skip."""
    cache = _OneDictCache()
    check = make_graph_node_check_semantic_cache(cache.get)
    state = {"messages": [HumanMessage(content=QUESTION)], "ctx": TEST_CTX}
    before = _skips("lookup", "follow_up")

    assert await check(state) == {"cache_lookup": "miss"}
    cache.entries[QUESTION] = (ANSWER, [])
    assert (await check(state))["cache_lookup"] == "hit"

    assert _skips("lookup", "follow_up") == before


async def test_a_turn_that_acted_is_counted_as_skipped_with_its_own_reason():
    cache = _OneDictCache()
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

    assert _skips("write", "acted") == before + 1 and cache.entries == {}


async def test_a_read_only_turn_is_counted_as_skipped_with_its_own_reason():
    cache = _OneDictCache()
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)
    before = _skips("write", "read_only")

    state = {"messages": [HumanMessage(content=QUESTION), AIMessage(content="I can't do that in read-only mode.")], "ctx": TEST_CTX, "read_only": True}

    assert await write(state) == {"cache_write": "skipped_read_only"}
    assert _skips("write", "read_only") == before + 1 and cache.entries == {}


async def test_with_the_cache_off_nothing_is_reported_or_counted():
    """Off is a setting, not a decision per turn: no name in the trace and no skip counted for it."""
    cache = _OneDictCache()
    check = make_graph_node_check_semantic_cache(cache.get, enabled=False)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS, enabled=False)
    later_turn = {"messages": [HumanMessage(content=QUESTION), AIMessage(content=ANSWER), HumanMessage(content=QUESTION)], "ctx": TEST_CTX}
    before = (_skips("lookup", "follow_up"), _skips("write", "follow_up"))

    assert await check(later_turn) == {} and await write(later_turn) == {}

    assert (_skips("lookup", "follow_up"), _skips("write", "follow_up")) == before


async def test_a_state_with_no_question_is_not_called_a_follow_up():
    """No human message means nothing to look up or store under: it is neither a miss nor a skip by the follow-up rule."""
    cache = _OneDictCache()
    check = make_graph_node_check_semantic_cache(cache.get)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)
    state = {"messages": [AIMessage(content=ANSWER)], "ctx": TEST_CTX}
    before = (_skips("lookup", "follow_up"), _skips("write", "follow_up"))

    assert await check(state) == {} and await write(state) == {}

    assert (_skips("lookup", "follow_up"), _skips("write", "follow_up")) == before and cache.entries == {}


def test_a_new_turn_forgets_the_last_turns_cache_outcome():
    """`validate_input` resets both names each turn: a turn that never reaches the cache (a refusal) must not show the last turn's."""
    state = {"messages": [HumanMessage(content=QUESTION)], "cache_lookup": "hit", "cache_write": "stored"}

    updates = graph_node_validate_input(state, {"configurable": {"ctx": TEST_CTX}})

    assert updates["cache_lookup"] is None and updates["cache_write"] is None
