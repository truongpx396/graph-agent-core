"""`make_graph_node_retrieve_context` — fetches relevant docs (and this
principal's memories) before the agent reasons (GRAPH_PATTERNS.md pattern
20).

The search callable is injected (`GraphDeps.search_docs`, defaulting to `graph/build.py`'s
`default_search`), so this module imports nothing from the composition root.
"""
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from app.agent.graph.messages import (
    human_text,
    is_courtesy,
    is_system_run_opening,
    last_human_message,
    previous_human_message,
    retrieval_query,
)
from app.agent.graph.state import State
from app.core import metrics
from app.core.security import SecurityCtx

logger = logging.getLogger(__name__)


# --- Node: enrich context (multi-step pattern) ---
def make_graph_node_retrieve_context(
    search: Callable[[str, "SecurityCtx | None"], Awaitable[tuple[str, list[dict[str, Any]]]]],
) -> Callable[[State], Awaitable[dict[str, Any]]]:
    """Factory, not a plain function, because retrieve_context needs a
    search client — same rationale as make_graph_node_agent for `agent`. Tests
    inject a fake via `make_graph_node_retrieve_context(fake)(state)` instead of
    monkeypatching a module global (see tests/agent/graph/test_nodes.py).
    """

    async def graph_node_retrieve_context(state: State) -> dict[str, Any]:
        """Fetch relevant docs (and this principal's memories) before the
        agent reasons, plus citation records for each numbered source
        (pattern 20).

        Reliability: degrade, never fail the run. This is enrichment, not
        the agent's only path to this data — the LLM can still call the
        search_docs tool directly and get ToolNode's error recovery. A
        Qdrant/embedding blip costs a worse first guess, not the whole
        turn — contrast with `agent`, which has no fallback and gets
        AGENT_RETRY_POLICY instead.

        `search` is awaited directly (not `asyncio.to_thread`'d) since the
        rerank leg moved to a dedicated reranker HTTP container; the
        still-CPU-bound sparse-embedding leg gets its own narrower
        `asyncio.to_thread` inside `qdrant_store.hybrid_search`.
        """
        last_human = last_human_message(state["messages"])
        # Record the question's index here (not re-deriving "last human message"
        # later, which would find a synthetic retry_output message after a
        # few loop rounds) so agent() can put history_summary/context on the
        # question — see State.context_anchor_index.
        #
        # The question's own index, found by identity: it is NOT always the last message.
        # `compact_history` runs just before this node and whatever a node returns is
        # appended, so when compaction fires its breadcrumb sits after the question, and
        # `len(messages) - 1` put the summary and the context AFTER the question (and made
        # `previous_human_message` see the current question as "the previous turn").
        messages = state["messages"]
        anchor = (
            next((i for i in range(len(messages) - 1, -1, -1) if messages[i] is last_human), len(messages) - 1)
            if last_human is not None
            else len(messages) - 1
        )
        if last_human is None:
            return {"context": "", "citations": [], "context_anchor_index": anchor}
        # Not a degrade (nothing failed): a greeting has nothing to search for, and what the search returned for one was noise the model had to ignore
        # (pattern 136). The model can still call `search_docs` itself if it wants to.
        if is_courtesy(human_text(last_human)):
            metrics.agent_context_retrieval_skipped_total.labels(reason="courtesy").inc()
            return {"context": "", "citations": [], "context_anchor_index": anchor}
        # Nor does a system run's opening: it names a playbook and a reference, and its words matched a page about skills (pattern 164). The playbook
        # searches with what the item is about.
        if is_system_run_opening(human_text(last_human)):
            metrics.agent_context_retrieval_skipped_total.labels(reason="system_run").inc()
            return {"context": "", "citations": [], "context_anchor_index": anchor}
        try:
            query = retrieval_query(
                human_text(last_human), previous_human_message(state["messages"], anchor)
            )
            context, citations = await search(query, state.get("ctx"))
            return {"context": context, "citations": citations, "context_anchor_index": anchor}
        except Exception as exc:  # noqa: BLE001 - degrade, never crash the turn
            logger.warning(
                "context retrieval failed; continuing without pre-fetched context",
                extra={"node": "retrieve_context", "error_class": type(exc).__name__},
            )
            metrics.agent_context_retrieval_degraded_total.inc()
            return {"context": "", "citations": [], "context_anchor_index": anchor}

    return graph_node_retrieve_context
