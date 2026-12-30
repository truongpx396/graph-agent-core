"""The `tools` node's own announcements: what each call is, as it starts, and what became of it, as it ends (specs/025, GRAPH_PATTERNS.md pattern 118).

Why an override and not `astream_events`' tool callbacks: `on_tool_start` carries no tool call id, so two parallel calls of one tool cannot be paired, and a
tool that RAISES emits no end event at all, so a client showed it running until the answer. `_arun_one` is private API of `langgraph.prebuilt`;
`tests/agent/graph/test_tool_node.py` fails if an upgrade stops calling it.
"""
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, cast

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import AIMessage, ToolCall
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from app.agent.cost import metering
from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.state import State
from app.agent.graph.stream_events import STREAM_EVENT
from app.agent.graph.tool_display import (
    connect_of,
    failure_of,
    label_of,
    outcome_of,
    result_message,
    subject_of,
    summary_of,
)
from app.core.errors import ErrorKind
from app.ports.outbound.domains import ToolDisplay

# In `config["configurable"]` for one run of the tool node: the ids of the calls approved without a person.
AUTO_APPROVED_CONFIG_KEY = "auto_approved_calls"


def _start_event(call: ToolCall, capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay]) -> dict[str, Any]:
    start: dict[str, Any] = {
        "type": "tool_start",
        "tool": call["name"],
        "args": call["args"],
        "call_id": call["id"],
        "label": label_of(call["name"], display),
        "tier": tool_capability(call["name"], capabilities),
        "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
    }
    if subject := subject_of(call, display):
        start["subject"] = subject
    return start


def announcing_refusals(
    guard: Callable[[State], dict[str, Any]], capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay]
) -> Callable[..., Awaitable[dict[str, Any]]]:
    """`tool_batch_guard`, announcing each call it answered with "connect this app first" as the refused step the tools node would have: that is
    where a client gets its connect card from (TOOL_PATTERNS.md 215). A call refused for any other reason is a slip of the model's and stays unsaid."""

    async def graph_node_tool_batch_guard(state: State, config: RunnableConfig) -> dict[str, Any]:
        update = guard(state)
        answers = {message.tool_call_id: message for message in update.get("messages") or []}
        for call in cast(AIMessage, state["messages"][-1]).tool_calls:
            if connect := connect_of(call["name"], answers.get(call["id"]), display):
                end = {"type": "tool_end", "tool": call["name"], "call_id": call["id"], "outcome": "refused", "duration_ms": 0,
                       "kind": ErrorKind.BLOCKED.value, "connect": connect}
                await adispatch_custom_event(STREAM_EVENT, _start_event(call, capabilities, display), config=config)
                await adispatch_custom_event(STREAM_EVENT, end, config=config)
        return update

    return graph_node_tool_batch_guard


class AnnouncingToolNode(ToolNode):
    def __init__(self, tools: Sequence[BaseTool], *, capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay], **kwargs: Any) -> None:
        super().__init__(tools, **kwargs)
        self._capabilities, self._display = capabilities, display

    async def _arun_one(self, call: ToolCall, input_type: Any, config: RunnableConfig) -> Any:
        name, call_id = call["name"], call["id"]
        start = _start_event(call, self._capabilities, self._display)
        # A write nobody was asked about says so on its own step (pattern 134).
        if call_id in (config.get("configurable") or {}).get(AUTO_APPROVED_CONFIG_KEY, ()) and start["tier"] != "read_only":
            start["auto_approved"] = True
        await adispatch_custom_event(STREAM_EVENT, start, config=config)
        started = time.monotonic()
        # A delegated run that fails has spent money its state never hands back: the turn's total is then unknown, not smaller.
        with metering.lost_usage() as lost:
            output = await super()._arun_one(call, input_type, config)
        message = result_message(output, call_id)
        outcome = outcome_of(message)
        # A call that needs an account connected first said no: the step is refused, and the client shows a connect card (specs/038 FR-046).
        connect = connect_of(name, message, self._display) if outcome == "ok" else None
        if connect:
            outcome = "refused"
        end: dict[str, Any] = {"type": "tool_end", "tool": name, "call_id": call_id, "outcome": outcome, "duration_ms": int((time.monotonic() - started) * 1000)}
        if outcome == "refused":
            end["kind"] = ErrorKind.BLOCKED.value
        if connect:
            end["connect"] = connect
        if outcome == "ok" and (summary := summary_of(name, message, self._display)):
            end["summary"] = summary
        # Said on the step, or a person sees "didn't work" and cannot tell a slip of the model's from a service that is down.
        if outcome == "error" and (reason := failure_of(message)):
            end["summary"] = reason
        await adispatch_custom_event(STREAM_EVENT, end, config=config)
        if lost and message is not None and not isinstance(output, Command):
            return Command(update={"messages": [message], "turn_usage": [metering.UNKNOWN_USAGE]})
        return output
