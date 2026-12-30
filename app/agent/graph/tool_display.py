"""The facts about a tool call that every client renders (specs/025): its label, tier and effect, the identity of an approval pause, and what became of
a call. All of it is computed here from the domain's `ToolDisplay` and capabilities, so no client parses arguments or guesses a risk.

Text a call put into the words (the model's arguments, a tool's result) is scrubbed and bounded. A `describe` or `summarize` that raises costs the
words, never the turn or the pause.
"""
import hashlib
import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import ToolCall, ToolMessage
from langgraph.types import Command

from app.agent.graph.loop_guards import tool_capability
from app.core.scrubbing import scrub
from app.core.tool_runtime import NO_CTX_REFUSAL
from app.ports.outbound.domains import Effect, ToolDisplay

logger = logging.getLogger(__name__)

EFFECT_CHARS = 400  # enough to see what will happen, not enough for a pasted document to fill the card
FIELD_CHARS = 120  # a target, an audience, a summary line
SUBJECT_CHARS = 80  # what a call is about, on its one row
FIELD_VALUE_CHARS = 800  # one labelled row of a card: a message or a description, in full unless it is a document
MAX_FIELDS = 6

_UNDESCRIBED = Effect("Runs with the details below")
_UNDESCRIBED_READ = Effect("Looks something up. Nothing is changed", reversible=True)


def bounded(text: str, limit: int) -> str:
    """Scrubbed, one line, at most `limit` characters."""
    flat = " ".join(scrub(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def bounded_lines(text: str, limit: int) -> str:
    """Scrubbed and at most `limit` characters, keeping the lines the writer chose: spaces folded within a line, blank lines dropped. A card shows it as written, so a
    reply of three short paragraphs does not become one wall of words."""
    lines = [" ".join(line.split()) for line in scrub(text).splitlines()]
    flat = "\n".join(line for line in lines if line)
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _fields(effect: Effect) -> list[dict[str, str]]:
    return [{"label": bounded(label, FIELD_CHARS), "value": _row(value)} for label, value in effect.fields[:MAX_FIELDS]]


def _row(value: str) -> str:
    """A row's value. A cut one says how much a person is not shown: they are approving that too (an email of 20,000 characters shows its first 800)."""
    shown, whole = bounded_lines(value, FIELD_VALUE_CHARS), bounded_lines(value, len(value) + 1)
    return shown if shown == whole else f"{shown}\n[{len(whole) - len(shown) + 1:,} more characters are not shown here]"


def label_of(name: str, display: Mapping[str, ToolDisplay]) -> str:
    """The tool's label; for a name without one (a model's invention, a plugin that declares none), the name as words, never as an identifier."""
    entry = display.get(name)
    return entry.label if entry else bounded(name.replace("_", " ").capitalize(), FIELD_CHARS)


def _effect(call: ToolCall, tier: str, display: Mapping[str, ToolDisplay]) -> Effect:
    entry = display.get(call["name"])
    if entry is not None and entry.describe is not None:
        try:
            return entry.describe(call["args"])
        except Exception as exc:  # noqa: BLE001 - words for a card: the person still sees the arguments, and the call still needs approval
            logger.warning("tool_describe_failed", extra={"tool": call["name"], "error_class": type(exc).__name__})
    return _UNDESCRIBED_READ if tier == "read_only" else _UNDESCRIBED


def claims_of(display: Mapping[str, ToolDisplay]) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Each tool that has ways an answer says it did its work (`ToolDisplay.claims`), with the label a person is told it by: what `claimed_but_not_run` is bound to."""
    return {name: (label_of(name, display), entry.claims) for name, entry in display.items() if entry.claims}


def approval_id(tool_calls: list[ToolCall]) -> str:
    """The identity of one pause: of exactly the calls and arguments it asks about. Derived, not random, because LangGraph runs the pausing node again
    on resume, and a call the model proposes anew has a new call id, so an answer to an earlier pause can never match a later one."""
    asked = json.dumps([[tc["id"], tc["name"], tc["args"]] for tc in tool_calls], sort_keys=True, default=str)
    return f"apr_{hashlib.sha256(asked.encode()).hexdigest()[:32]}"


def approval_items(tool_calls: list[ToolCall], capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay]) -> list[dict[str, Any]]:
    """One item per pending call, in the calls' order (`ApprovalItem`)."""
    items = []
    for call in tool_calls:
        tier = tool_capability(call["name"], capabilities)
        effect = _effect(call, tier, display)
        items.append(
            {
                "call_id": call["id"],
                "tier": tier,
                "title": label_of(call["name"], display),
                "effect": bounded(effect.text, EFFECT_CHARS),
                "target": bounded(effect.target, FIELD_CHARS) if effect.target else None,
                "visible_to": bounded(effect.visible_to, FIELD_CHARS) if effect.visible_to else None,
                "reversible": effect.reversible,
                # Only when there are some: a pause that carries none looks as it always did.
                **({"fields": _fields(effect)} if effect.fields else {}),
            }
        )
    return items


def approval_request(tool_calls: list[ToolCall], *, capabilities: Mapping[str, str], display: Mapping[str, ToolDisplay]) -> dict[str, Any]:
    """What a pause carries besides the calls: its identity and the facts about each call. Stored with the interrupt, so a reloaded page reads the same card."""
    return {"approval_id": approval_id(tool_calls), "items": approval_items(tool_calls, capabilities, display)}


def subject_of(call: ToolCall, display: Mapping[str, ToolDisplay]) -> str | None:
    """What this call is about, in a few words, or None. The arguments are the model's, not yet validated."""
    entry = display.get(call["name"])
    if entry is None or entry.subject is None:
        return None
    try:
        subject = entry.subject(call["args"])
    except Exception as exc:  # noqa: BLE001 - words for a row: the call runs and is reported without them
        logger.warning("tool_subject_failed", extra={"tool": call["name"], "error_class": type(exc).__name__})
        return None
    if not subject:
        return None
    quoted = subject.startswith('"')
    cut = bounded(subject, SUBJECT_CHARS - 1 if quoted else SUBJECT_CHARS)
    # A quoted search cut short keeps its closing quote.
    return f'{cut}"' if quoted and not cut.endswith('"') else cut or None


def result_message(output: object, call_id: str | None) -> ToolMessage | None:
    """The ToolMessage a call produced, whether the tool node returned it or wrapped it in a `Command` (run_subagent)."""
    if isinstance(output, ToolMessage):
        return output
    if isinstance(output, Command) and isinstance(output.update, dict):
        return next((m for m in output.update.get("messages", []) if isinstance(m, ToolMessage) and m.tool_call_id == call_id), None)
    return None


def outcome_of(message: ToolMessage | None) -> str:
    """`error` (it raised, or its arguments were invalid), `refused` (it said no: no usable security context, or not on the domain's allowlist), else `ok`."""
    if message is None:
        return "ok"
    if message.status == "error":
        return "error"
    return "refused" if message.content == NO_CTX_REFUSAL else "ok"


def connect_of(name: str, message: ToolMessage | None, display: Mapping[str, ToolDisplay]) -> dict[str, str] | None:
    """What the person must connect before this call can run (the `tool_end` event's `connect`), or None. specs/038 FR-046."""
    entry = display.get(name)
    if entry is None or entry.connect is None or message is None or not isinstance(message.content, str):
        return None
    try:
        prompt = entry.connect(message.content)
    except Exception as exc:  # noqa: BLE001 - a card is a nicety: the step is still reported, and the model still has the refusal's words
        logger.warning("tool_connect_failed", extra={"tool": name, "error_class": type(exc).__name__})
        return None
    if prompt is None:
        return None
    return {"kind": prompt.kind, "app": bounded(prompt.app, FIELD_CHARS), "app_name": bounded(prompt.app_name, FIELD_CHARS),
            "message": bounded(prompt.message, EFFECT_CHARS)}


def summary_of(name: str, message: ToolMessage | None, display: Mapping[str, ToolDisplay]) -> str | None:
    entry = display.get(name)
    if entry is None or entry.summarize is None or message is None or not isinstance(message.content, str):
        return None
    try:
        summary = entry.summarize(message.content)
    except Exception as exc:  # noqa: BLE001 - a summary is a nicety: the call and its outcome are reported without it
        logger.warning("tool_summary_failed", extra={"tool": name, "error_class": type(exc).__name__})
        return None
    return bounded(summary, FIELD_CHARS) if summary else None


# What `friendly_tool_error` wrote for the model, read back for a person. A raised error's own text can name a table, a host or a path, so only the kinds
# listed here are put in words, and only a rejected argument is quoted: its message is a rule of ours or pydantic's, and the value given is left out.
_REJECTED = re.compile(r"^Tool failed \(ValidationError: \d+ validation errors? for \S+\n(?:(?P<where>\S+)\n)?  (?P<rule>.+?) \[type=")
_TIMED_OUT = "Tool failed (TimeoutError"
_MAY_HAVE_RUN = " timed out, but its effect may already have been applied"
_STORE_FAULT = "the data store rejected a valid request"


def failure_of(message: ToolMessage | None) -> str | None:
    """Why a call failed, in a few words for a person, or None when all there is to say is that it did."""
    if message is None or not isinstance(message.content, str):
        return None
    said = message.content
    if found := _REJECTED.match(said):
        rule = found["rule"].removeprefix("Value error, ")
        rule = "is missing" if rule == "Field required" else rule.removeprefix("Input ")
        return bounded(f"Not a valid request: {(found['where'] or '').replace('_', ' ')} {rule}", FIELD_CHARS)
    if said.startswith(_TIMED_OUT):
        return "It took too long to answer"
    if _MAY_HAVE_RUN in said:
        return "It took too long to answer, so it may or may not have gone through"
    return "The service could not read its data" if _STORE_FAULT in said else None
