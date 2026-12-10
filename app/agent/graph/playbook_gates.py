"""A system run's playbook keeps some rules in code (specs/037): a call a rule forbids is refused before it reaches a person, and the model is told why.

Why code and not only the playbook's prose: the prose is a request, and a small model that is asked "never log an incident for an unconfirmed report" did it with
the report's own verdict, "Unconfirmed", written three lines above. A person was the only thing between that and a record in the incident log, and a person reads a
card, not the reasoning behind it. A gate is the same rule where it cannot be talked past: the call is not offered for approval at all.

`PlaybookGate` (`app/ports/outbound/domains.py`) is the domain's declaration; `tool_guards.batch_problem` asks `gate_refusal` for each batch. A gate only ever REMOVES a
call. It never approves one: whatever it lets through still waits for a person (constitution Principle II).
"""
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolCall, ToolMessage

from app.agent.graph.messages import NOT_RUN, human_text, is_user_message
from app.core.system_runs import parse_first_message
from app.ports.outbound.domains import PlaybookGate


def opening_playbook(messages: Sequence[BaseMessage]) -> str | None:
    """The playbook a system run was started to follow, read from its opening message; None for a conversation a person started."""
    first = next((m for m in messages if is_user_message(m)), None)
    start = parse_first_message(human_text(first)) if first is not None else None
    return start.playbook if start is not None else None


def ran_calls(messages: Sequence[BaseMessage]) -> dict[str, Mapping[str, Any]]:
    """The arguments of the latest call of each tool that RAN. A call with no result yet (the batch being judged), one a person declined or a guard refused
    (`NOT_RUN`) and one that failed is not a call that ran: a verdict that was refused is not a verdict on record."""
    issued = {call["id"]: call for message in messages if isinstance(message, AIMessage) for call in message.tool_calls or [] if call.get("id")}
    ran: dict[str, Mapping[str, Any]] = {}
    for message in messages:
        if isinstance(message, ToolMessage) and message.tool_call_id in issued and message.artifact != NOT_RUN and message.status != "error":
            ran[issued[message.tool_call_id]["name"]] = issued[message.tool_call_id]["args"]
    return ran


def gate_refusal(tool_calls: Sequence[ToolCall], messages: Sequence[BaseMessage], gates: Sequence[PlaybookGate]) -> str | None:
    """Why this batch may not go on, in words for the model, or None. Only the gates of the run's own playbook are asked, and only about the tools in the batch."""
    if not gates:
        return None
    playbook = opening_playbook(messages)
    if playbook is None:
        return None
    named = {call["name"] for call in tool_calls}
    ran = ran_calls(messages)
    for gate in gates:
        if gate.playbook == playbook and named & gate.tools and (reason := gate.check(ran)):
            return reason
    return None
