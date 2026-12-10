"""What a person sees of a conversation's stored messages, and which of those is an answer they can rate.

Moved out of `stream.py` when ratings needed the same filtering: the transcript a person is shown and the answer their rating names must agree.
"""
import re
from collections.abc import Iterator, Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.agent.graph.messages import (
    ANSWER_TRACE_KEY,
    COMPACTION_MARKER_KEY,
    is_retry_artifact,
)


def text_content(content: str | list[Any]) -> str:
    """LangChain message `.content` is either a plain str or a list of
    multimodal parts (GRAPH_PATTERNS.md pattern 44 — an attached image
    rides alongside text in the same list); this flattens either shape to
    plain text. Shared by _run_graph_stream's token-chunk handling and the
    transcript replay below, rather than duplicating the same normalization
    at each call site."""
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return content


def visible_messages(stored: Sequence[BaseMessage]) -> Iterator[tuple[str, str, BaseMessage]]:
    """`(role, text, message)` for what the person actually saw, in order. Omitted: `SystemMessage`s, `ToolMessage`s, a tool-calling `AIMessage` with
    no text, and retry artifacts (`messages.RETRY_ARTIFACT_KEY`: the corrective feedback `retry_output` wrote, the answer it rejected, or an untrusted
    answer a fallback replaced), since the person neither said nor saw them. One exception: a compact_history breadcrumb (`COMPACTION_MARKER_KEY`) comes
    back as `"system"`, so a replay shows older turns were cut rather than silently missing."""
    for m in stored:
        if is_retry_artifact(m):
            continue  # retry feedback and the answer it rejected were never part of the conversation
        if isinstance(m, HumanMessage):
            role = "user"
        elif isinstance(m, AIMessage):
            role = "assistant"
        elif isinstance(m, SystemMessage) and m.additional_kwargs.get(COMPACTION_MARKER_KEY):
            role = "system"
        else:
            continue
        text = text_content(m.content)
        if text:
            yield role, text, m


def answer_id(message: object) -> str | None:
    """The id a rating names an answer by, or None for what is not one. Unlike a message's place in the transcript it does not change when older
    messages are compacted away. Only a whole answer has one: text beside tool calls is the model on its way to an answer."""
    if isinstance(message, AIMessage) and not message.tool_calls and not is_retry_artifact(message) and text_content(message.content):
        return message.id
    return None


_TRACE_ID = re.compile(r"[0-9a-f]{32}")


def first_trace_id(stored: Sequence[BaseMessage]) -> str | None:
    """The trace the conversation's first model turn was written in (`messages.ANSWER_TRACE_KEY`), for a person looking for a run in Langfuse (specs/034, Part 8). Only a
    whole 32-character hex id is returned, so nothing else a message carries can reach a link built from it. None for a conversation that was not traced."""
    for message in stored:
        found = message.additional_kwargs.get(ANSWER_TRACE_KEY) if isinstance(message, AIMessage) else None
        if isinstance(found, str) and _TRACE_ID.fullmatch(found):
            return found
    return None
