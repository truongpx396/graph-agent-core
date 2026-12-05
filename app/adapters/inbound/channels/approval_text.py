"""What a person is asked to decide, in words: the one text every chat channel shows beside its Approve and Reject buttons (Telegram's, Slack's).

It is plain text (the channel decides how to send it: Slack escapes it first), built from the server's own description of each pending call (`items`: title, effect,
where, who sees it, whether it can be undone) and the call's arguments, clipped so a pasted document cannot flood a chat.
"""
import json
from typing import Any

_ARG_CHARS = 160  # per argument: enough to see what will happen, not enough to flood a chat with a pasted document
_TEXT_CHARS = 3000  # Telegram's limit is 4096 and Slack's section text 3000: one text fits both


def _shorten(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= _ARG_CHARS else text[: _ARG_CHARS - 1] + "…"


def render(tool_calls: list[dict[str, Any]], items: list[dict[str, Any]] | None = None) -> str:
    """What the person is asked to decide: every pending call in the server's words (`items`: title, effect, where, who sees it, whether it can be
    undone), then its arguments, clipped. An API that sends no items gets the call by name."""
    lines = ["⚠️ This needs your approval before it runs:", ""]
    described: list[dict[str, Any] | None] = list(items) if items and len(items) == len(tool_calls) else [None] * len(tool_calls)
    for call, item in zip(tool_calls, described, strict=True):
        raw_args = call.get("args")
        args = raw_args if isinstance(raw_args, dict) else {}
        shown = ", ".join(f"{key}={_shorten(value)}" for key, value in args.items())
        if item is None:
            lines.append(f"• {call.get('name', '?')}({shown})")
            continue
        facts = [
            item.get("target"),
            f"seen by: {item['visible_to']}" if item.get("visible_to") else None,
            None if item.get("reversible") else "cannot be undone",
        ]
        lines += [f"• {item.get('title', '?')}", f"  {_shorten(item.get('effect', ''))}"]
        if any(facts):
            lines.append("  " + " · ".join(fact for fact in facts if fact))
        if shown:
            lines.append(f"  details: {shown}")
    text = "\n".join(lines)
    return text if len(text) <= _TEXT_CHARS else text[: _TEXT_CHARS - 1] + "…"
