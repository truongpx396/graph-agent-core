"""What the web client's context panel shows (`GET /chat/sessions/{thread_id}/context`): how much of the window a conversation takes, and what
it has used."""
import asyncio
import logging
from typing import Any

from app.agent.cost import spend
from app.agent.graph.context_tokens import context_usage
from app.agent.runtime import core as runtime_module
from app.core import metrics
from app.core.security import SecurityCtx

logger = logging.getLogger(__name__)


async def _used(ctx: SecurityCtx, thread_id: str) -> dict[str, Any] | None:
    try:
        return await spend.conversation_usage(ctx["tenant"], ctx["principal"], thread_id)
    except Exception as exc:  # noqa: BLE001 - a figure in a panel: the context breakdown beside it is still worth showing
        metrics.agent_cost_governance_degraded_total.labels(path="conversation_usage_read").inc()
        logger.warning("conversation_usage_unavailable", extra={"error_class": type(exc).__name__})
        return None


async def _last_call(ctx: SecurityCtx, thread_id: str) -> dict[str, Any] | None:
    try:
        return await spend.last_call(ctx["tenant"], ctx["principal"], thread_id)
    except Exception as exc:  # noqa: BLE001 - a hint beside a ring: the rest of the panel is still worth showing
        metrics.agent_cost_governance_degraded_total.labels(path="last_model_call_read").inc()
        logger.warning("last_model_call_unavailable", extra={"error_class": type(exc).__name__})
        return None


async def get_context_usage(thread_id: str, ctx: SecurityCtx) -> dict[str, Any]:
    """Ownership of the thread is the CALLER's job (`sessions.session_belongs_to`), as for `get_session_messages`; `ctx` here scopes the usage read."""
    graph = await runtime_module.init_graph_async()
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    breakdown = await asyncio.to_thread(context_usage, state.values)  # encoding a long history would stall the event loop
    used, last = await asyncio.gather(_used(ctx, thread_id), _last_call(ctx, thread_id))
    return {**breakdown, "conversation_usage": used, "last_model_call": last}
