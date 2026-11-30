"""Numbers what a tool found as sources of the turn (GRAPH_PATTERNS.md pattern 130).

`search_docs` numbers its results from 1 on its own, which is all a caller outside the graph needs. Inside a turn that is the same `[1]` the
pre-fetched block already uses, and nothing recorded the tool's passages: `check_output` compared an answer's `[2]` with the PRE-FETCHED `[2]`,
found nothing in common and removed the marker, so a correctly cited answer reached the person with no sources.
"""
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import ToolMessage
from langgraph.types import Command

from app.agent.tools.builtin import ToolSources, format_sources
from app.core.untrusted import frame_untrusted


def _number(marker: str) -> int:
    digits = marker.strip("[]")
    return int(digits) if digits.isdigit() else 0


def number_tool_sources(output: Any, citations: Sequence[dict[str, Any]]) -> Any:
    """`output` of the tool node with every result that carries `ToolSources` renumbered, and those sources added to the state's `citations`.

    In the order of the calls, so two searches in one batch never share a number. A passage the turn already numbered (the pre-fetch found it, or an
    earlier search) keeps that number: listed twice, it would be cited twice. `output` is returned as it came when no result carries sources."""
    known = list(citations)
    markers = {(c.get("title"), c.get("text")): c["marker"] for c in known}
    highest = max((_number(c["marker"]) for c in known), default=0)
    found = False
    for item in output if isinstance(output, list) else [output]:
        update = item.update if isinstance(item, Command) else item
        if not isinstance(update, dict):
            continue
        for message in update.get("messages", []):
            if not (isinstance(message, ToolMessage) and isinstance(message.artifact, ToolSources)):
                continue
            numbered = []
            for record in message.artifact.records:
                passage = (record.get("title"), record.get("text"))
                marker = markers.get(passage)
                if marker is None:
                    highest += 1
                    marker = markers[passage] = f"[{highest}]"
                    known.append({**record, "marker": marker})
                numbered.append({**record, "marker": marker})
            message.content = frame_untrusted(format_sources(numbered))
            message.artifact = None  # `citations` holds them now; kept here too, every checkpoint would store each passage twice more
            found = True
    if not found:
        return output
    return [*output, {"citations": known}] if isinstance(output, list) else {**output, "citations": known}
