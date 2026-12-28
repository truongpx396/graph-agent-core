"""The `tools` node's own announcements: what each call is, as it starts, and what became of it, as it ends (specs/025, GRAPH_PATTERNS.md pattern 118).

Why an override and not `astream_events`' tool callbacks: `on_tool_start` carries no tool call id, so two parallel calls of one tool cannot be paired, and a
tool that RAISES emits no end event at all, so a client showed it running until the answer. `_arun_one` is private API of `langgraph.prebuilt`;
`tests/agent/graph/test_tool_node.py` fails if an upgrade stops calling it.
"""
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from langchain_core.callbacks.manager import adispatch_custom_event
from langchain_core.messages import ToolCall
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from app.agent.cost import metering
from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.stream_events import STREAM_EVENT
from app.agent.graph.tool_display import (
    connect_of,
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


class AnnouncingToolNode(ToolNode):
    def __init__(self, tools: Sequence[BaseTool], *, capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay], **kwargs: Any) -> None:
        super().__init__(tools, **kwargs)
        self._capabilities, self._display = capabilities, display

    async def _arun_one(self, call: ToolCall, input_type: Any, config: RunnableConfig) -> Any:
        name, call_id = call["name"], call["id"]
        start: dict[str, Any] = {
            "type": "tool_start",
            "tool": name,
            "args": call["args"],
            "call_id": call_id,
            "label": label_of(name, self._display),
            "tier": tool_capability(name, self._capabilities),
            "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        }
        if subject := subject_of(call, self._display):
            start["subject"] = subject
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
        await adispatch_custom_event(STREAM_EVENT, end, config=config)
        if lost and message is not None and not isinstance(output, Command):
            return Command(update={"messages": [message], "turn_usage": [metering.UNKNOWN_USAGE]})
        return output
