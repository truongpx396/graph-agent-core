"""`/compact`: a person asks for the earlier turns of their conversation to be summarized now (GRAPH_PATTERNS.md pattern 133).

Not a turn: nothing the person typed reaches the model, no tool is bound and no node runs. It is still a model call that writes a thread, so it
takes what a turn takes: the spend checks and a budget hold before the call, and, in the worker, the conversation's lock. Ownership is the
CALLER's job, as for every function here that takes a thread id (the API checks it before it queues the job).
"""
import asyncio
import logging
from collections.abc import AsyncGenerator
from typing import Any

from langchain_core.runnables import RunnableConfig, RunnableLambda

from app.agent.graph.compaction import Compaction, CompactOnRequest
from app.agent.graph.hitl import paused_approval_async
from app.agent.runtime import core as runtime_module
from app.agent.runtime.stream import CancelCheck, _BudgetHold, _turn_trace
from app.core import gateway, metrics
from app.core.config import REQUEST_TIMEOUT_SECONDS
from app.core.errors import ErrorCode, ErrorEnvelope, error_origin
from app.core.security import SecurityCtx, valid_ctx

logger = logging.getLogger(__name__)

NOTHING_TO_COMPACT = "There is nothing to compact yet: only the latest exchange is in this conversation."
_UNCHANGED = "The conversation could not be summarized, so nothing was changed."


def _error(envelope: ErrorEnvelope, outcome: str) -> dict[str, Any]:
    metrics.agent_compact_requests_total.labels(outcome=outcome).inc()
    return {"type": "error", "content": envelope.message, **envelope.to_dict()}


async def _refusal(ctx: SecurityCtx) -> ErrorEnvelope | None:
    """The checks a new turn makes before it may spend."""
    if not valid_ctx(ctx):
        metrics.agent_missing_ctx_total.inc()
        return ErrorEnvelope(ErrorCode.INTERNAL, _UNCHANGED)
    if await runtime_module.chat_model_refused_as_unpriced():
        return runtime_module.model_unpriced_envelope()
    return await runtime_module.allowance_refusal(ctx)


async def astream_events_compact(thread_id: str, ctx: SecurityCtx, cancel_check: CancelCheck | None = None) -> AsyncGenerator[dict[str, Any], None]:
    """Chat stream events: `compacted`, a `system_note` and `done`; or a `system_note` and `done` when there was nothing to do; or one `error`,
    with the thread as it was. A stop pressed while the model is writing the summary means it is not applied."""
    refusal = await _refusal(ctx)
    if refusal is not None:
        yield _error(refusal, "refused")
        return

    async with _BudgetHold(ctx):
        graph = await runtime_module.init_graph_async()
        cfg: RunnableConfig = {"configurable": {"thread_id": thread_id, "ctx": ctx}}
        # Writing the thread would discard the pause: the call a person was asked about would be gone, neither run nor declined.
        pending = await paused_approval_async(graph, cfg)
        if pending is not None:
            envelope = (
                ErrorEnvelope(ErrorCode.PENDING_APPROVAL, "This conversation has a pending approval. Answer or cancel it, then compact.")
                if pending["resumable"]
                else ErrorEnvelope(ErrorCode.CHECKPOINT_INCOMPATIBLE, "A request from before an app update is still open. Send a message first, then compact.")
            )
            yield _error(envelope, "refused")
            return
        values = (await graph.aget_state(cfg)).values

        try:
            with _turn_trace("chat-compact", thread_id, "/compact") as (trace, callbacks):
                # The state is closed over, not passed as the run's input: a trace must not carry the state dict (constitution Principle V).
                async def summarize(_: str, config: RunnableConfig) -> Compaction:
                    compact_on_request: CompactOnRequest = graph.compact_on_request  # type: ignore[attr-defined]  # stashed by build_graph
                    return await compact_on_request(values, config)

                traced = RunnableLambda(summarize)  # type: ignore[arg-type, var-annotated]  # its overloads list no async function that takes a config
                result: Compaction = await asyncio.wait_for(traced.ainvoke(thread_id, config={**cfg, "callbacks": callbacks}), timeout=REQUEST_TIMEOUT_SECONDS)
                trace.update(output=result.outcome)
        except Exception as exc:  # noqa: BLE001 - any failure leaves the thread unchanged and must reach the person as one error event
            logger.warning("compact_on_request_failed", extra={"error_class": type(exc).__name__, "origin": error_origin(exc)})
            if isinstance(exc, TimeoutError):
                envelope = ErrorEnvelope(ErrorCode.TIMEOUT, f"Summarizing took longer than {REQUEST_TIMEOUT_SECONDS}s, so nothing was changed.")
            elif gateway.note_budget_stop(exc):
                envelope = gateway.budget_envelope()
            else:
                envelope = ErrorEnvelope(ErrorCode.INTERNAL, _UNCHANGED, details={"error_class": type(exc).__name__})
            yield _error(envelope, "failed")
            return

        if result.outcome == "summary_unusable":
            logger.warning("compact_on_request_summary_unusable")
            yield _error(ErrorEnvelope(ErrorCode.INTERNAL, _UNCHANGED), "failed")
            return
        if result.update is None:
            metrics.agent_compact_requests_total.labels(outcome="nothing_to_compact").inc()
            yield {"type": "system_note", "content": NOTHING_TO_COMPACT}
            yield {"type": "done"}
            return
        if cancel_check is not None and await cancel_check():
            yield _error(ErrorEnvelope(ErrorCode.CANCELLED, "Cancelled by user."), "cancelled")
            return
        # `as_node` names a node whose only edge is to END, so nothing is left pending. Without it LangGraph infers the node that wrote last,
        # whose router would then run on the edited thread. The node itself does not run (tests/agent/runtime/test_compact.py).
        await graph.aupdate_state(cfg, result.update, as_node="context_window_exceeded")
        metrics.agent_compact_requests_total.labels(outcome="compacted").inc()

    turns = f"{result.turns} earlier turn{'' if result.turns == 1 else 's'}"
    yield {"type": "compacted"}
    yield {"type": "system_note", "content": f"Summarized {turns}. The latest exchange is kept word for word."}
    yield {"type": "done"}
