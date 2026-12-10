"""A playbook's progress in a conversation: its numbered steps, and which of them the tool calls so far show done (docs/CHANNEL_PATTERNS.md 166).

The steps are the skill's own text, read from disk. A step's tools are the ones it names in backticks that its domain has. A step is done when one of
them RAN; a step that names none is `untracked`, because the app sees calls, not judgment. So `skipped` says that no tool the step names ran before the
turn ended, not that the step was ignored: a draft reply, for one, is written with no tool.

What a tick cannot say, the board says beside it (specs/037): each named tool's own state (a step that names five tools and ran one is not the same as
one that ran all five), the calls that ran for the step with what each was about (a page's address, a search's words), and the condition a skill gives a
step that applies only sometimes (`when:` in its frontmatter), so a step that did not run for want of it is not shown as a miss.

Which playbook: a system run's, from its opening (what it was started to follow, even when it loaded another, which is worth seeing); otherwise the last
skill `use_skill` loaded, counted from the turn that loaded it.
"""
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.messages import AIMessage, BaseMessage, ToolCall, ToolMessage

from app.agent.graph.hitl import paused_request
from app.agent.graph.messages import (
    CANCELLED_BY_REQUEST,
    NOT_RUN,
    REJECTED_BY_REVIEWER,
    human_text,
    is_user_message,
)
from app.agent.graph.tool_display import label_of, subject_of, summary_of
from app.agent.runtime import core as runtime_module
from app.agent.tools import skill_catalog
from app.core.system_runs import THREAD_PREFIX, parse_first_message
from app.ports.outbound.domains import ToolDisplay, domain_catalog

Phase = Literal["running", "waiting", "ended", "stopped"]
Status = Literal["done", "waiting", "declined", "skipped", "todo", "untracked"]

_ITEM = re.compile(r"^\d+\.\s+(?P<text>\S.*)$")
_BOLD_LEAD = re.compile(r"^\*\*(?P<lead>.+?)\*\*")
_NAMED = re.compile(r"`([a-z][a-z0-9_]*)`")
_TITLE_MAX = 140
_ENDED: frozenset[Phase] = frozenset({"ended", "stopped"})


ToolState = Literal["ran", "waiting", "declined", "not_run"]
MAX_CALLS_SHOWN = 6  # per step, the latest: a step that searched twenty times is not twenty rows


@dataclass(frozen=True)
class Step:
    title: str
    tools: tuple[str, ...]
    when: str | None = None  # the skill's own words for when the step applies, if it does not always


_NESTED = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")


def _title(item: list[str]) -> str:
    """A step's bold lead ("**Read it.**"), else its first sentence, as plain text. The sentence may wrap onto the item's next lines, up to a blank line
    or a nested list."""
    lines = [item[0]]
    for line in item[1:]:
        if not line.strip() or _NESTED.match(line):
            break
        lines.append(line.strip())
    paragraph = " ".join(lines)
    lead = _BOLD_LEAD.match(paragraph)
    # A sentence ends at a stop followed by a capital: "e.g. if" is not one.
    text = lead["lead"] if lead else re.split(r"(?<=[.:])\s+(?=[A-Z*`])", paragraph, maxsplit=1)[0]
    text = text.replace("**", "").replace("`", "").strip().rstrip(".:").strip()
    return text if len(text) <= _TITLE_MAX else text[: _TITLE_MAX - 1].rstrip() + "…"


def playbook_steps(body: str, tools: Sequence[str], when: Mapping[int, str] | None = None) -> list[Step]:
    """The body's top-level numbered list. An item runs on through its indented and blank lines; text at the margin ends it. `when` is the skill's
    frontmatter note for the steps that apply only sometimes, by number."""
    items: list[list[str]] = []
    current: list[str] | None = None
    for line in body.splitlines():
        if found := _ITEM.match(line):
            current = [found["text"]]
            items.append(current)
        elif current is not None and (not line.strip() or line[:1].isspace()):
            current.append(line)
        else:
            current = None
    known = set(tools)
    notes = when or {}
    return [
        Step(_title(item), tuple(dict.fromkeys(name for name in _NAMED.findall("\n".join(item)) if name in known)), notes.get(number))
        for number, item in enumerate(items, start=1)
    ]


def _visible(record: skill_catalog.SkillRecord, domain: str) -> bool:
    return record.domains is None or domain in record.domains


def _loaded(messages: Sequence[BaseMessage], catalog: dict[str, skill_catalog.SkillRecord], domain: str) -> list[tuple[str, int]]:
    """Each skill `use_skill` loaded, in order, with the index of the message that opened its turn. A call that did not run, or named no skill this
    domain has, loaded nothing."""
    results = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage) and m.name == "use_skill"}
    loaded: list[tuple[str, int]] = []
    turn_start = 0
    for index, message in enumerate(messages):
        if is_user_message(message):
            turn_start = index
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls or []:
            name = (call.get("args") or {}).get("name")
            result = results.get(call.get("id") or "")
            record = catalog.get(name) if isinstance(name, str) else None
            if call["name"] == "use_skill" and result is not None and result.artifact != NOT_RUN and record is not None and _visible(record, domain):
                loaded.append((record.name, turn_start))
    return loaded


def _opening_playbook(messages: Sequence[BaseMessage]) -> str | None:
    first = next((m for m in messages if is_user_message(m)), None)
    start = parse_first_message(human_text(first)) if first is not None else None
    return start.playbook if start is not None else None


def _outcomes(messages: Sequence[BaseMessage]) -> tuple[set[str], set[str]]:
    """The tools that ran, and the ones a person declined (or a stop cancelled). A call refused before it ran, or that failed, is neither."""
    ran: set[str] = set()
    declined: set[str] = set()
    for message in messages:
        if not isinstance(message, ToolMessage) or not message.name:
            continue
        if message.content in (REJECTED_BY_REVIEWER, CANCELLED_BY_REQUEST):  # by its text too: one written before NOT_RUN existed has no artifact
            declined.add(message.name)
        elif message.artifact != NOT_RUN and message.status != "error":
            ran.add(message.name)
    return ran, declined


def _ran_calls(messages: Sequence[BaseMessage]) -> list[tuple[ToolCall, ToolMessage]]:
    """Each call that RAN, in order, with its result: what `_outcomes` counts as ran, with the arguments the model sent."""
    issued = {call["id"]: call for message in messages if isinstance(message, AIMessage) for call in message.tool_calls or [] if call.get("id")}
    return [
        (issued[message.tool_call_id], message)
        for message in messages
        if isinstance(message, ToolMessage)
        and message.name
        and message.tool_call_id in issued
        and message.content not in (REJECTED_BY_REVIEWER, CANCELLED_BY_REQUEST)
        and message.artifact != NOT_RUN
        and message.status != "error"
    ]


def _tool_state(tool: str, ran: set[str], declined: set[str], pending: set[str]) -> ToolState:
    if tool in ran:
        return "ran"
    if tool in pending:
        return "waiting"
    return "declined" if tool in declined else "not_run"


def _phase(messages: Sequence[BaseMessage], *, waiting: bool, in_flight: bool) -> Phase:
    if waiting:
        return "waiting"
    if in_flight:
        return "running"
    last = messages[-1] if messages else None
    return "ended" if isinstance(last, AIMessage) and not last.tool_calls else "stopped"


def _status(step: Step, ran: set[str], declined: set[str], pending: set[str], phase: Phase) -> Status:
    tools = set(step.tools)
    if not tools:
        return "untracked"
    if tools & ran:
        return "done"
    if tools & pending:
        return "waiting"
    if tools & declined:
        return "declined"
    return "skipped" if phase in _ENDED else "todo"


def playbook_progress(
    messages: Sequence[BaseMessage],
    *,
    domain: str,
    system_run: bool,
    pending: set[str] | None,
    in_flight: bool,
    tools: dict[str, str],
    display: Mapping[str, ToolDisplay] | None = None,
) -> dict[str, Any] | None:
    """The progress of the conversation's playbook, or None when it follows none. `pending` is the paused batch's tool names (None when not paused),
    `tools` the domain's tool names and their labels, `display` how each call is told about (what a call was about, what it found)."""
    catalog = skill_catalog.get_skills()
    loaded = _loaded(messages, catalog, domain)
    expected = _opening_playbook(messages) if system_run else None
    name = expected or (loaded[-1][0] if loaded else None)
    record = catalog.get(name) if name else None
    if record is None or not _visible(record, domain):
        return None
    scoped = messages if expected else messages[loaded[-1][1] :]
    phase = _phase(messages, waiting=pending is not None, in_flight=in_flight)
    ran, declined = _outcomes(scoped)
    shown = display or {}
    calls = _ran_calls(scoped)
    waiting = pending or set()
    steps = playbook_steps(record.body, list(tools), record.when)
    return {
        "skill": record.name,
        "loaded": any(skill == record.name for skill, _ in loaded),
        "also_loaded": list(dict.fromkeys(skill for skill, _ in loaded if skill != record.name)),
        "phase": phase,
        "steps": [
            {
                "title": step.title,
                "when": step.when,
                "tools": [
                    {"name": tool, "label": tools[tool], "state": _tool_state(tool, ran, declined, waiting), "count": sum(1 for call, _ in calls if call["name"] == tool)}
                    for tool in step.tools
                ],
                "calls": [
                    {"call_id": message.tool_call_id, "tool": call["name"], "label": tools[call["name"]], "subject": subject_of(call, shown), "summary": summary_of(call["name"], message, shown)}
                    for call, message in [pair for pair in calls if pair[0]["name"] in step.tools][-MAX_CALLS_SHOWN:]
                ],
                "status": _status(step, ran, declined, waiting, phase),
            }
            for step in steps
        ],
    }


def _domain_tools(domain: str) -> tuple[dict[str, str], Mapping[str, ToolDisplay]]:
    """The domain's tools and what a person is told each is called, as the runtime card lists them (`discovery.py`), and how each is displayed."""
    manifest, plugin = domain_catalog.get().resolve(domain)
    display = plugin.tool_display()
    labels = {tool.name: label_of(tool.name, display) for tool in plugin.tools() if not manifest.allowed_tools or tool.name in manifest.allowed_tools}
    return labels, display


async def get_playbook_progress(thread_id: str, domain: str, *, in_flight: bool) -> dict[str, Any] | None:
    """`GET /chat/sessions/{thread_id}/steps`. No ctx, as for `get_session_messages`: whether the caller may read the conversation is the route's check."""
    graph = await runtime_module.init_graph_async()
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    asked = paused_request(state)
    pending = None if asked is None else {call["name"] for call in asked.get("tool_calls", []) if isinstance(call, dict) and "name" in call}
    labels, display = _domain_tools(domain)
    return playbook_progress(
        state.values.get("messages", []),
        domain=domain,
        system_run=thread_id.startswith(THREAD_PREFIX),
        pending=pending,
        in_flight=in_flight,
        tools=labels,
        display=display,
    )
