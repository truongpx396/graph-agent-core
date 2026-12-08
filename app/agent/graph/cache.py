"""Semantic-cache node pair (GRAPH_PATTERNS.md pattern 22):
`make_graph_node_check_semantic_cache`/`graph_edge_route_after_check_semantic_cache` (read side — a hit
short-circuits to a final answer, no LLM call, no retrieval) and
`make_graph_node_write_semantic_cache` (write-through side, skipped on a hit).

Two scopes (`CacheScope`, `app/ports/outbound/retrieval.py`). A conversation's FIRST question is looked up among that person's first questions of every
thread: its meaning does not depend on the conversation. A question AFTER the first is looked up and stored only inside its own thread, and only when it
could stand on its own (`_later_turn_skip`): "yes" and "and for March?" repeat verbatim at different points of one thread and each means something else there.

The cache read/write callables are injected (`GraphDeps.cache_get`/`cache_set`, defaulting to
`graph/build.py`'s `default_cache_get`/`default_cache_set`), so this module imports nothing from the
composition root.
"""
from collections.abc import Mapping
from typing import Any, Literal, Protocol

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig

from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.messages import (
    COMPACTION_MARKER_KEY,
    current_turn_messages,
    human_text,
    is_system_run_opening,
    is_user_message,
    last_human_message,
    points_back,
    previous_human_message,
)
from app.agent.graph.state import State
from app.core import metrics
from app.core.config import (
    SEMANTIC_CACHE_MIN_QUESTION_CHARS,
    SEMANTIC_CACHE_THREADS_ENABLED,
)
from app.core.security import SecurityCtx
from app.ports.outbound.retrieval import CacheScope


class CacheGet(Protocol):
    async def __call__(self, ctx: SecurityCtx | None, query: str, *, scope: CacheScope | None = None) -> tuple[str, list[dict[str, Any]]] | None: ...


class CacheSet(Protocol):
    async def __call__(
        self, ctx: SecurityCtx | None, query: str, answer: str, citations: list[dict[str, Any]], *, scope: CacheScope | None = None
    ) -> None: ...


def _skipped(op: str, reason: str) -> str:
    """Counts a deliberate skip and names it for the trace. A turn the cache was never allowed to answer is not a miss, and is not nothing either:
    both left `{}` in the node's output and no count, so a repeated question in a thread that never hit looked like a cache that did not work."""
    metrics.agent_semantic_cache_skipped_total.labels(op=op, reason=reason).inc()
    return f"skipped_{reason}"


def _thread_of(config: RunnableConfig | None) -> str | None:
    thread = ((config or {}).get("configurable") or {}).get("thread_id")
    return str(thread) if thread else None


def _is_the_conversations_first_question(messages: list[Any]) -> bool:
    """True only for the first thing the person asked in this thread. Anything after it ("yes", "do it", "more detail please", "and for March?")
    means nothing on its own, so a lookup across conversations matches whatever similar short message was cached in another one, and the cached answer
    belongs there (PRODUCTION_REVIEW.md R33). A first question is the only one whose meaning does not depend on the conversation.

    A compaction breadcrumb counts as an earlier conversation: `compact_history` replaces the older turns, so a long thread can have no earlier human
    message left in `messages` and still not be at its start."""
    last_index = next((i for i in range(len(messages) - 1, -1, -1) if is_user_message(messages[i])), None)
    if last_index is None:
        return False
    if previous_human_message(messages, last_index) is not None:
        return False
    return not any(getattr(m, "additional_kwargs", {}).get(COMPACTION_MARKER_KEY) for m in messages[:last_index])


def _later_turn_skip(text: str, thread: str | None) -> str | None:
    """Why a question after the first must not use the cache, or None when it may (inside its thread).

    A thread alone is not enough: "yes" at turn 3 and "yes" at turn 7 are the same text with another meaning each. So a question has to be long enough
    to carry its own meaning, not point back at the conversation, and (on the write side, `ungrounded`) have had an answer found in documents.
    None of the three is proof, and `points_back` knows English only; each narrows what is left, and the thread bounds what a wrong answer can reach."""
    if not SEMANTIC_CACHE_THREADS_ENABLED:
        return "later_turns_off"
    if not thread:
        return "no_thread"
    if len(text.strip()) < SEMANTIC_CACHE_MIN_QUESTION_CHARS:
        return "too_short"
    if points_back(text):
        return "points_back"
    return None


# --- Node: semantic cache lookup (GRAPH_PATTERNS.md pattern 22) ---
def make_graph_node_check_semantic_cache(
    cache_get: CacheGet,
    *,
    enabled: bool = True,
) -> Any:
    """Factory, same rationale as make_graph_node_retrieve_context: needs an
    injected client so tests can fake it (see tests/agent/graph/test_nodes.py) instead
    of monkeypatching app.adapters.outbound.redis.semantic_cache directly.
    """

    async def graph_node_check_semantic_cache(state: State, config: RunnableConfig | None = None) -> dict[str, Any]:
        """A hit short-circuits to a final AIMessage — no LLM call, no
        retrieval — the entire point of a semantic cache. `cache_hit` lets
        write_semantic_cache skip re-caching an answer already served
        from cache.

        A miss returns `{}` and routing continues to retrieve_context;
        `semantic_cache.get` already swallows its own failures (a real
        miss and a degraded lookup both return None), so no try/except
        is needed here.
        """
        # The node stays in the graph whatever the setting, so the topology does not change with it (a paused conversation's checkpoint names nodes).
        if not enabled:
            return {}
        last_human = last_human_message(state["messages"])
        if last_human is None:
            return {}  # no question to look up: neither a miss nor a skip
        question = human_text(last_human)
        # Two runs' openings differ only in their reference, so they look like one question: a hit would hand one item's answer to another (pattern 164).
        if is_system_run_opening(question):
            return {"cache_lookup": _skipped("lookup", "system_run")}
        if _is_the_conversations_first_question(state["messages"]):
            hit = await cache_get(state.get("ctx"), question)
        else:
            thread = _thread_of(config)
            if (reason := _later_turn_skip(question, thread)) is not None:
                return {"cache_lookup": _skipped("lookup", reason)}
            hit = await cache_get(state.get("ctx"), question, scope=CacheScope(thread=thread, later=True))
        if hit is None:
            return {"cache_lookup": "miss"}
        answer, citations = hit
        return {
            "messages": [AIMessage(content=answer)],
            "citations": citations,
            "cache_hit": True,
            "cache_lookup": "hit",
        }

    return graph_node_check_semantic_cache


def graph_edge_route_after_check_semantic_cache(state: State) -> Literal["compact_history", "check_output"]:
    """A hit is already an answer and goes straight to check_output. A miss is the first point
    a turn is known to need the model, so it is where history compaction (an LLM call) runs,
    before retrieval: after moderation and the cache, never before them (pattern 25)."""
    return "check_output" if state.get("cache_hit") else "compact_history"


def _turn_acted(state: State, tool_capabilities: Mapping[str, str]) -> bool:
    """True if the CURRENT turn called any tool that is not `read_only`. An
    undeclared tool counts as `outward` (`tool_capability`'s fail-closed
    default). Only this turn: an earlier turn's write says nothing about this
    one's answer."""
    return any(
        tool_capability(call["name"], tool_capabilities) != "read_only"
        for message in current_turn_messages(state["messages"])
        for call in (getattr(message, "tool_calls", None) or [])
    )


# --- Node: semantic cache write-through (GRAPH_PATTERNS.md pattern 22) ---
def make_graph_node_write_semantic_cache(
    cache_set: CacheSet,
    tool_capabilities: Mapping[str, str],
    *,
    enabled: bool = True,
) -> Any:
    """Factory, same rationale as make_graph_node_check_semantic_cache.
    `tool_capabilities` is the calling domain's own tier map (`build_graph`
    passes it), used to tell a turn that merely answered from one that acted."""

    async def graph_node_write_semantic_cache(state: State, config: RunnableConfig | None = None) -> dict[str, Any]:
        """Only reached once a turn is confirmed final (graph_edge_route_after_check_output's
        non-retry branch) — never caches an answer about to be retried.

        Skips the write when `cache_hit` is set: nothing new to learn from
        a cache-served turn, and re-writing would waste work on the FAST
        path. Only a genuine miss (a real agent turn) writes here.

        Also skips a turn that called a tool that is not `read_only`. A cached
        answer is replayed with no model call and no approval pause, so caching
        "Remembered." / "Ticket #123 created" turned the next near-identical
        request into that sentence with nothing done — and with every write
        otherwise gated behind a person's approval, an approval bypassed
        (the cache hit never reaches `human_approval`). An answer that came
        from reading is still worth caching; an answer that came from acting is
        not an answer to be repeated.

        A question after the first is stored only when it passes the same test as its lookup (`_later_turn_skip`) AND its answer was grounded
        (`used_citations`): an answer found in documents is the evidence the question did not depend on the conversation.
        """
        if state.get("cache_hit") or not enabled:
            return {}
        last_human = last_human_message(state["messages"])
        if last_human is None:
            return {}  # no question to store an answer under
        if _turn_acted(state, tool_capabilities):
            return {"cache_write": _skipped("write", "acted")}
        if state.get("read_only"):
            return {"cache_write": _skipped("write", "read_only")}  # an answer that says "I can't do that in read-only mode" must not be replayed to a turn that could
        last = state["messages"][-1]
        content = getattr(last, "content", "") or ""
        if not content:
            return {}
        question = human_text(last_human)
        if is_system_run_opening(question):
            return {"cache_write": _skipped("write", "system_run")}
        citations = state.get("used_citations") or []
        thread = _thread_of(config)
        if _is_the_conversations_first_question(state["messages"]):
            await cache_set(state.get("ctx"), question, content, citations, scope=CacheScope(thread=thread))
            return {"cache_write": "stored"}
        if (reason := _later_turn_skip(question, thread)) is not None:
            return {"cache_write": _skipped("write", reason)}
        if not citations:
            return {"cache_write": _skipped("write", "ungrounded")}
        await cache_set(state.get("ctx"), question, content, citations, scope=CacheScope(thread=thread, later=True))
        return {"cache_write": "stored"}

    return graph_node_write_semantic_cache
