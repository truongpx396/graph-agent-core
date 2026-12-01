"""A conversation's context breakdown (`GET /chat/sessions/{thread_id}/context`): what the web client's meter shows."""
import asyncio
from typing import Any

from app.agent.graph.context_tokens import context_usage
from app.agent.runtime import core as runtime_module


async def get_context_usage(thread_id: str) -> dict[str, Any]:
    """No `ctx`, like `get_session_messages`: ownership of the thread is the CALLER's job (`sessions.session_belongs_to`)."""
    graph = await runtime_module.init_graph_async()
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    return await asyncio.to_thread(context_usage, state.values)  # encoding a long history would stall the event loop
