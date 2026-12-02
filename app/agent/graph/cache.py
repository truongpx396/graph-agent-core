"""Semantic-cache node pair (GRAPH_PATTERNS.md pattern 22):
`make_graph_node_check_semantic_cache`/`graph_edge_route_after_check_semantic_cache` (read side — a hit
short-circuits to a final answer, no LLM call, no retrieval) and
`make_graph_node_write_semantic_cache` (write-through side, skipped on a hit).

The cache read/write callables are injected (`GraphDeps.cache_get`/`cache_set`, defaulting to
`graph/build.py`'s `default_cache_get`/`default_cache_set`), so this module imports nothing from the
composition root.
"""
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal

from langchain_core.messages import AIMessage

from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.messages import (
    COMPACTION_MARKER_KEY,
    current_turn_messages,
    human_text,
    is_user_message,
    last_human_message,
    previous_human_message,
)
from app.agent.graph.state import State
from app.core import metrics
from app.core.security import SecurityCtx


def _skipped(op: str, reason: str) -> str:
    """Counts a deliberate skip and names it for the trace. A turn the cache was never allowed to answer is not a miss, and is not nothing either:
    both left `{}` in the node's output and no count, so a repeated question in a thread that never hit looked like a cache that did not work."""
    metrics.agent_semantic_cache_skipped_total.labels(op=op, reason=reason).inc()
    return f"skipped_{reason}"


def _is_the_conversations_first_question(messages: list[Any]) -> bool:
    """True only for the first thing the person asked in this thread. Anything after it ("yes", "do it", "more detail please", "and for March?")
    means nothing on its own, so a lookup by meaning matches whatever similar short message was cached, in another conversation, and the cached answer
    belongs there (PRODUCTION_REVIEW.md R33). A first question is the only one whose meaning does not depend on the conversation.

    A compaction breadcrumb counts as an earlier conversation: `compact_history` replaces the older turns, so a long thread can have no earlier human
    message left in `messages` and still not be at its start."""
    last_index = next((i for i in range(len(messages) - 1, -1, -1) if is_user_message(messages[i])), None)
    if last_index is None:
        return False
    if previous_human_message(messages, last_index) is not None:
        return False
    return not any(getattr(m, "additional_kwargs", {}).get(COMPACTION_MARKER_KEY) for m in messages[:last_index])


# --- Node: semantic cache lookup (GRAPH_PATTERNS.md pattern 22) ---
def make_graph_node_check_semantic_cache(
    cache_get: Callable[["SecurityCtx | None", str], Awaitable[tuple[str, list[dict[str, Any]]] | None]],
    *,
    enabled: bool = True,
) -> Callable[[State], Awaitable[dict[str, Any]]]:
    """Factory, same rationale as make_graph_node_retrieve_context: needs an
    injected client so tests can fake it (see tests/agent/graph/test_nodes.py) instead
    of monkeypatching app.adapters.outbound.redis.semantic_cache directly.
    """

    async def graph_node_check_semantic_cache(state: State) -> dict[str, Any]:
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
            return {}  # no question to look up: neither a miss nor a follow-up
        if not _is_the_conversations_first_question(state["messages"]):
            return {"cache_lookup": _skipped("lookup", "follow_up")}
        hit = await cache_get(state.get("ctx"), human_text(last_human))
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
    cache_set: Callable[["SecurityCtx | None", str, str, list[dict[str, Any]]], Awaitable[None]],
    tool_capabilities: Mapping[str, str],
    *,
    enabled: bool = True,
) -> Callable[[State], Awaitable[dict[str, Any]]]:
    """Factory, same rationale as make_graph_node_check_semantic_cache.
    `tool_capabilities` is the calling domain's own tier map (`build_graph`
    passes it), used to tell a turn that merely answered from one that acted."""

    async def graph_node_write_semantic_cache(state: State) -> dict[str, Any]:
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
        """
        if state.get("cache_hit") or not enabled:
            return {}
        last_human = last_human_message(state["messages"])
        if last_human is None:
            return {}  # no question to store an answer under: not a follow-up
        if not _is_the_conversations_first_question(state["messages"]):
            return {"cache_write": _skipped("write", "follow_up")}  # the other half of the rule in check_semantic_cache: only a first question is ever stored, so none is replayed against a follow-up
        if _turn_acted(state, tool_capabilities):
            return {"cache_write": _skipped("write", "acted")}
        if state.get("read_only"):
            return {"cache_write": _skipped("write", "read_only")}  # an answer that says "I can't do that in read-only mode" must not be replayed to a turn that could
        last = state["messages"][-1]
        content = getattr(last, "content", "") or ""
        if not content:
            return {}
        await cache_set(
            state.get("ctx"), human_text(last_human), content, state.get("used_citations") or []
        )
        return {"cache_write": "stored"}

    return graph_node_write_semantic_cache
