"""What a conversation takes of the context window, in estimated tokens (pattern 13). One estimate for both who ask: `compact_history`, which
summarizes past HISTORY_TOKEN_CEILING, and the context meter a person reads, so the meter reaching the ceiling is what a compaction follows.

Also what one model call adds to the per-turn token limit (pattern 10).

No tokenizer for the models behind the gateway, so cl100k stands in: directional, not the provider's count.
"""
import json
from collections.abc import Mapping, Sequence
from typing import Any

import tiktoken
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agent.graph.messages import is_retry_artifact, without_stale_tool_results
from app.core.config import (
    CONTEXT_WINDOW_TOKENS,
    HISTORY_TOKEN_CEILING,
    STALE_TOOL_RESULT_MAX_CHARS,
)

# Built once: not cheap to rebuild per call.
_ENCODING = tiktoken.get_encoding("cl100k_base")
# An attached image is stored as a data URI. Counted as text, one 300 KB picture was 286,000 tokens; a provider bills a few hundred to a few thousand.
IMAGE_TOKENS = 1_000
SKILL_TOOL_NAMES = frozenset({"skill_search", "use_skill"})


def text_tokens(text: str) -> int:
    # `disallowed_special=()`: by default a message that merely quotes "<|endoftext|>" raises.
    return len(_ENCODING.encode(text, disallowed_special=()))


def _message_tokens(message: BaseMessage) -> int:
    content = message.content or ""
    count: int
    if isinstance(content, list):
        parts = [part if isinstance(part, dict) else {"type": "text", "text": str(part)} for part in content]
        count = text_tokens("".join(str(p.get("text", "")) for p in parts)) + IMAGE_TOKENS * sum(p.get("type") != "text" for p in parts)
    else:
        count = text_tokens(content)
    if isinstance(message, AIMessage) and message.tool_calls:
        count += text_tokens(json.dumps([{"name": c["name"], "args": c["args"]} for c in message.tool_calls], default=str))
    return count


def token_counts(messages: list[BaseMessage]) -> list[int]:
    """One count per message, as the model is sent it: 0 for what it never sees again (a system breadcrumb, a retry artifact), and an earlier turn's long
    tool result as the short note that replaces it. Counting what is not sent paid for a summary and a trim earlier than needed."""
    sent = without_stale_tool_results(messages, STALE_TOOL_RESULT_MAX_CHARS)
    return [0 if isinstance(m, SystemMessage) or is_retry_artifact(m) else _message_tokens(m) for m in sent]


def overhead_tokens(system_prompt: str, tools: Sequence[BaseTool]) -> dict[str, int]:
    """What every call carries besides the conversation."""
    return {"system_prompt": text_tokens(system_prompt), "tools": sum(text_tokens(json.dumps(convert_to_openai_tool(t))) for t in tools)}


def context_usage(values: Mapping[str, Any]) -> dict[str, Any]:
    """The breakdown of a thread's stored state. Read from the state each time, so a compaction shows at once. The system prompt and tools are
    None until a model call has recorded them: unknown, not zero."""
    messages = values.get("messages") or []
    history = {"message_tokens": 0, "tool_result_tokens": 0, "skill_tokens": 0}
    for message, count in zip(messages, token_counts(messages), strict=True):
        if not isinstance(message, ToolMessage):
            history["message_tokens"] += count
        elif message.name in SKILL_TOOL_NAMES:
            history["skill_tokens"] += count
        else:
            history["tool_result_tokens"] += count
    overhead = values.get("context_overhead") or {}
    parts: dict[str, int | None] = {
        "system_prompt_tokens": overhead.get("system_prompt"),
        "tools_tokens": overhead.get("tools"),
        **history,
        "retrieved_tokens": text_tokens(values.get("context") or ""),
        "summary_tokens": text_tokens(values.get("history_summary") or ""),
    }
    return {
        "window_tokens": CONTEXT_WINDOW_TOKENS,
        "compact_at_tokens": HISTORY_TOKEN_CEILING,
        "used_tokens": sum(count or 0 for count in parts.values()),
        **parts,
    }


def tokens_against_budget(usage: Mapping[str, Any], previous_input: int, *, count_resent: bool) -> int:
    """What one call adds to the turn's token limit. Unless `count_resent`, only what is new: what the model wrote, and what the prompt grew by since
    this turn's previous call (tool results, retry feedback). The turn's first prompt is the conversation so far and counts nothing. A provider
    that reports no prompt size has the whole call counted: a limit that cannot tell fails toward stopping."""
    total = int(usage.get("total_tokens") or 0)
    prompt = int(usage.get("input_tokens") or 0)
    if count_resent or not prompt:
        return total
    grown = max(prompt - previous_input, 0) if previous_input else 0
    return max(total - prompt, 0) + grown
