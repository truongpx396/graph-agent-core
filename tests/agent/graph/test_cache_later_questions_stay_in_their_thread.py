"""A question after the first uses the answer cache, but only inside its own thread, and not when it is short or points back (R33, pattern 22).

R33's bug: `check_semantic_cache` looked up the person's last message alone, by meaning, among everything that person asked in the last hour in ANY
conversation. "yes", "do it", "more detail please" and "and for March?" mean nothing on their own, so they matched whatever similar short message was
cached, and the answer belonged to another conversation. The first fix was to stop using the cache after the first question at all; that also stopped a
repeated, self-contained question ("What is a LangGraph checkpointer?" asked twice in one thread) from hitting.

Now: a first question is looked up across that person's threads, as before (and, when grounded, stored once more under its thread). A later question is
looked up and stored only under its thread (`CacheScope`), only when it is at least `SEMANTIC_CACHE_MIN_QUESTION_CHARS` long and does not point back at the
conversation, and is stored only when its answer was grounded. A thread alone is not enough: "yes" at turn 3 and "yes" at turn 7 are the same text.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from app.agent.graph import cache as graph_cache
from app.agent.graph.cache import (
    make_graph_node_check_semantic_cache,
    make_graph_node_write_semantic_cache,
)
from app.agent.graph.messages import COMPACTION_MARKER_KEY, RETRY_ARTIFACT_KEY
from app.ports.outbound.retrieval import CacheScope
from tests.conftest import TEST_CTX

CAPS = {"search_docs": "read_only"}
QUESTION = "What is a LangGraph checkpointer?"
THREAD = {"configurable": {"thread_id": "thread-a"}}
LATER = CacheScope(thread="thread-a", later=True)
CITED = [{"marker": "[1]", "text": "a checkpointer persists state"}]


class _Cache:
    def __init__(self):
        self.hit, self.asked, self.written = ("A cached answer.", []), [], []

    async def get(self, ctx, query, scope=None):
        self.asked.append((query, scope))
        return self.hit

    async def set(self, ctx, query, answer, citations, scope=None):
        self.written.append((query, answer, scope))


def _first_question(text=QUESTION):
    return {"messages": [HumanMessage(content=text)], "ctx": TEST_CTX}


def _later(text=QUESTION):
    return {
        "messages": [HumanMessage(content="What is the refund policy?"), AIMessage(content="Thirty days. Want the form?"), HumanMessage(content=text)],
        "ctx": TEST_CTX,
    }


def _answered(state, answer="Thirty days.", citations=()):
    return {**state, "messages": state["messages"] + [AIMessage(content=answer)], "used_citations": list(citations)}


# Short, or pointing back at the conversation: each must be told apart from a question that stands on its own.
SHORT = ["yes", "do it", "more detail please", "and for March?", "Còn tháng 3 thì sao bạn?"]
POINTS_BACK = ["Could you elaborate on that for me please?"]  # long enough, but "that" and "elaborate" refer to the conversation


async def test_a_first_question_is_looked_up_across_threads_with_no_scope():
    cache = _Cache()

    result = await make_graph_node_check_semantic_cache(cache.get)(_first_question(), THREAD)

    assert cache.asked == [(QUESTION, None)] and result["cache_hit"] is True and result["cache_lookup"] == "hit"


async def test_a_later_question_is_looked_up_only_inside_its_own_thread():
    cache = _Cache()

    result = await make_graph_node_check_semantic_cache(cache.get)(_later(), THREAD)

    assert cache.asked == [(QUESTION, LATER)] and result["cache_hit"] is True


@pytest.mark.parametrize(("text", "reason"), [*[(t, "too_short") for t in SHORT], *[(t, "points_back") for t in POINTS_BACK]])
async def test_a_short_or_back_referring_later_question_never_reaches_the_cache(text, reason):
    """The cache is skipped in both directions, so "yes" cannot be answered with what "yes" got earlier in the thread, and its answer is not kept."""
    cache = _Cache()

    looked_up = await make_graph_node_check_semantic_cache(cache.get)(_later(text), THREAD)
    stored = await make_graph_node_write_semantic_cache(cache.set, CAPS)(_answered(_later(text), citations=CITED), THREAD)

    assert looked_up == {"cache_lookup": f"skipped_{reason}"} and stored == {"cache_write": f"skipped_{reason}"}
    assert cache.asked == [] and cache.written == []


async def test_the_length_threshold_is_a_setting_and_its_boundary_is_inclusive(monkeypatch):
    cache = _Cache()
    check = make_graph_node_check_semantic_cache(cache.get)

    monkeypatch.setattr(graph_cache, "SEMANTIC_CACHE_MIN_QUESTION_CHARS", len(QUESTION))
    assert (await check(_later(), THREAD))["cache_lookup"] == "hit"

    monkeypatch.setattr(graph_cache, "SEMANTIC_CACHE_MIN_QUESTION_CHARS", len(QUESTION) + 1)
    assert await check(_later(), THREAD) == {"cache_lookup": "skipped_too_short"}


async def test_a_first_question_is_not_held_to_the_length_threshold():
    """Nothing before it for it to be mistaken for: a greeting is a fine first question, and the person-wide lookup is the behaviour from before R33."""
    cache = _Cache()

    result = await make_graph_node_check_semantic_cache(cache.get)(_first_question("hi"), THREAD)

    assert cache.asked == [("hi", None)] and result["cache_lookup"] == "hit"


async def test_a_later_question_with_no_known_thread_is_never_answered_from_the_persons_other_conversations():
    cache = _Cache()

    result = await make_graph_node_check_semantic_cache(cache.get)(_later(), None)

    assert result == {"cache_lookup": "skipped_no_thread"} and cache.asked == []


async def test_with_later_turns_off_only_a_first_question_uses_the_cache(monkeypatch):
    monkeypatch.setattr(graph_cache, "SEMANTIC_CACHE_THREADS_ENABLED", False)
    cache = _Cache()
    check = make_graph_node_check_semantic_cache(cache.get)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)

    assert (await check(_first_question(), THREAD))["cache_lookup"] == "hit"
    assert await check(_later(), THREAD) == {"cache_lookup": "skipped_later_turns_off"}
    assert await write(_answered(_later(), citations=CITED), THREAD) == {"cache_write": "skipped_later_turns_off"}

    assert cache.asked == [(QUESTION, None)] and cache.written == []


async def test_a_later_answer_is_stored_under_its_thread_only_when_it_was_grounded():
    cache = _Cache()
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)

    assert await write(_answered(_later(), "General knowledge, no documents."), THREAD) == {"cache_write": "skipped_ungrounded"}
    assert cache.written == []

    assert await write(_answered(_later(), "A checkpointer persists state [1].", CITED), THREAD) == {"cache_write": "stored"}

    assert cache.written == [(QUESTION, "A checkpointer persists state [1].", LATER)]


async def test_a_first_question_is_stored_with_its_thread_so_it_can_be_found_again_there():
    """The adapter writes the person-wide entry and, when grounded, a copy under this thread: that copy is what a repeat in the conversation hits."""
    cache = _Cache()
    write = make_graph_node_write_semantic_cache(cache.set, CAPS)

    assert await write(_answered(_first_question(), "A checkpointer persists state."), THREAD) == {"cache_write": "stored"}

    assert cache.written == [(QUESTION, "A checkpointer persists state.", CacheScope(thread="thread-a"))]


async def test_retry_feedback_is_not_an_earlier_question():
    """`retry_output`'s feedback is a HumanMessage tagged as an artifact: it is the graph's, not the person's."""
    cache = _Cache()
    state = {
        "messages": [
            HumanMessage(content=QUESTION),
            AIMessage(content="Too short.", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
            HumanMessage(content="Please expand.", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
        ],
        "ctx": TEST_CTX,
    }

    await make_graph_node_check_semantic_cache(cache.get)(state, THREAD)

    assert cache.asked == [(QUESTION, None)]


async def test_a_thread_whose_earlier_turns_were_compacted_away_is_still_a_later_question():
    """`compact_history` replaces older turns with a breadcrumb, so no earlier human message may be left in `messages`: it must not read as a first question."""
    cache = _Cache()
    state = {
        "messages": [SystemMessage(content="[3 earlier turns summarized.]", additional_kwargs={COMPACTION_MARKER_KEY: True}), HumanMessage(content=QUESTION)],
        "ctx": TEST_CTX,
    }

    await make_graph_node_check_semantic_cache(cache.get)(state, THREAD)

    assert cache.asked == [(QUESTION, LATER)]


async def test_tool_messages_between_the_turns_do_not_make_a_later_question_look_first():
    cache = _Cache()
    state = {
        "messages": [
            HumanMessage(content="look it up"),
            AIMessage(content="", tool_calls=[{"name": "search_docs", "args": {}, "id": "c1"}]),
            ToolMessage(content="found", tool_call_id="c1"),
            AIMessage(content="Found it."),
            HumanMessage(content=QUESTION),
        ],
        "ctx": TEST_CTX,
    }

    await make_graph_node_check_semantic_cache(cache.get)(state, THREAD)

    assert cache.asked == [(QUESTION, LATER)]


async def test_with_the_setting_off_neither_node_touches_the_cache_even_for_a_first_question():
    cache = _Cache()
    check = make_graph_node_check_semantic_cache(cache.get, enabled=False)
    write = make_graph_node_write_semantic_cache(cache.set, CAPS, enabled=False)

    assert await check(_first_question(), THREAD) == {}
    assert await write(_answered(_first_question()), THREAD) == {}

    assert cache.asked == [] and cache.written == []


async def test_the_nodes_stay_in_the_graph_whatever_the_setting(monkeypatch):
    """A paused conversation's checkpoint names nodes: a setting must not change the topology."""
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    from app.agent.graph import build as graph_build
    from app.agent.graph.build import GraphDeps
    from tests.ecorp import build_graph

    monkeypatch.setattr(graph_build, "SEMANTIC_CACHE_ENABLED", False)
    monkeypatch.setattr(graph_cache, "SEMANTIC_CACHE_THREADS_ENABLED", False)

    graph = build_graph(GraphDeps(llm=GenericFakeChatModel(messages=iter([]))))

    assert {"check_semantic_cache", "write_semantic_cache"} <= set(graph.get_graph().nodes)
