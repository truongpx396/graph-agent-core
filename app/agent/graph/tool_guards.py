"""The tool-batch guard: one node that turns a batch of tool calls the model should not have made into a
self-correcting retry, instead of running or surfacing it. `batch_problem` checks five problems in order
(`graph_edge_route_after_agent` routes on it and `tool_batch_guard` re-derives it, so there is one definition each):
- `too_many_tool_calls`: more than MAX_TOOL_CALLS_PER_TURN in one response (a confused model fanning out into
  dozens of searches);
- `invalid_tool_call`: a name that is not one of THIS domain's tools (a hallucinated or malformed call, seen
  with small models on Ollama's native tool-calling); a human at `human_approval` couldn't meaningfully
  approve a name that doesn't exist;
- `use_skill_without_search`: `use_skill` before `skill_search` this turn. SYSTEM_PROMPT requires searching
  first; without it the model guessed a name and narrated the "not found" failure into the answer (Langfuse
  `197ab4e1`);
- `playbook_gate`: a call a system run's playbook forbids at this point (an incident for a verdict the run recorded as unconfirmed): the domain's
  `PlaybookGate`, kept in code so a model cannot talk past it (`graph/playbook_gates.py`, specs/037);
- `unrunnable_app_write`: a connected-app write with no account to act through, or with arguments its tool does not take (`State.app_refusals`). It could only be refused after a person
  approved it, so nobody is asked: the call gets the refusal the tool would have given (TOOL_PATTERNS.md 215).

All five answer every pending call with a `ToolMessage` (`reject_tool_calls`) and loop back to `agent`, each
with its own counter in `app/core/metrics.py`.
"""
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from langchain_core.messages import AIMessage, BaseMessage, ToolCall

from app.agent.graph.loop_guards import use_skill_called_without_search
from app.agent.graph.messages import reject_tool_calls
from app.agent.graph.playbook_gates import gate_refusal, opening_playbook
from app.agent.graph.state import MAX_TOOL_CALLS_PER_TURN, State
from app.core import metrics
from app.ports.outbound.domains import PlaybookGate

BatchProblem = Literal["too_many_tool_calls", "invalid_tool_call", "use_skill_without_search", "playbook_gate", "unrunnable_app_write"]

# What the other calls of an `unrunnable_app_write` batch are told. A batch is approved or refused as one, so they did not run either.
_NOT_RUN_BESIDE_A_REFUSAL = (
    "This call did not run, because another call made with it could not run. "
    "Make this call again if it is still needed."
)


def offered_tools(state: State, tool_names: frozenset[str], read_only_names: frozenset[str] | None) -> frozenset[str]:
    """The tools THIS turn may call: all of the domain's, or only those that read in a read-only turn (pattern 122). A call to any other is not
    a call a turn can make, so it never reaches approval or the tools node."""
    return tool_names & read_only_names if state.get("read_only") and read_only_names is not None else tool_names


def invalid_tool_call_names(tool_calls: list[ToolCall], valid_tool_names: frozenset[str]) -> list[str]:
    """Names in this batch that aren't a registered tool at all — stricter than
    `tool_capability`'s "outward" default (which still assumes a real, just undeclared, tool).
    `valid_tool_names` is the calling domain's own tool set, bound by `build_graph`: there is no
    shared default, because "a registered tool" only means something relative to one domain."""
    return [tc["name"] for tc in tool_calls if tc["name"] not in valid_tool_names]


def batch_problem(
    tool_calls: list[ToolCall],
    messages: list[BaseMessage],
    valid_tool_names: frozenset[str],
    gates: Sequence[PlaybookGate] = (),
    app_refusals: Mapping[str, str] | None = None,
) -> BatchProblem | None:
    """The first problem with this batch, in the priority order above, or None. `app_refusals` is the state's: written with these calls."""
    if len(tool_calls) > MAX_TOOL_CALLS_PER_TURN:
        return "too_many_tool_calls"
    if invalid_tool_call_names(tool_calls, valid_tool_names):
        return "invalid_tool_call"
    if use_skill_called_without_search(tool_calls, messages):
        return "use_skill_without_search"
    if gate_refusal(tool_calls, messages, gates):
        return "playbook_gate"
    if app_refusals and any(tc["id"] in app_refusals for tc in tool_calls):
        return "unrunnable_app_write"
    return None


def _rejection_reason(
    problem: BatchProblem, tool_calls: list[ToolCall], valid_tool_names: frozenset[str], messages: list[BaseMessage], gates: Sequence[PlaybookGate]
) -> str:
    if problem == "too_many_tool_calls":
        return (
            f"Too many tool calls requested at once (limit: {MAX_TOOL_CALLS_PER_TURN}). "
            "Please make fewer, more targeted tool calls."
        )
    if problem == "invalid_tool_call":
        bad_names = sorted(set(invalid_tool_call_names(tool_calls, valid_tool_names)))
        names_text = ", ".join(repr(n) for n in bad_names) if bad_names else "one of them"
        return (
            f"I tried to call a tool that doesn't exist ({names_text}). Let me try again "
            "using only the tools actually available to me."
        )
    if problem == "playbook_gate":
        return gate_refusal(tool_calls, messages, gates) or "This playbook does not allow that call now."
    return (
        "You called use_skill without calling skill_search first this turn. "
        "Call skill_search now to find the exact name of a matching skill — "
        "if nothing matches well, don't guess a name; just answer directly "
        "using what you already have."
    )


_COUNTERS: dict[str, Any] = {
    "too_many_tool_calls": metrics.agent_tool_budget_exceeded_total,
    "invalid_tool_call": metrics.agent_invalid_tool_call_total,
    "use_skill_without_search": metrics.agent_use_skill_without_search_total,
    "unrunnable_app_write": metrics.agent_unrunnable_app_write_total,
}


def graph_node_tool_batch_guard(
    state: State, valid_tool_names: frozenset[str], read_only_tool_names: frozenset[str] | None = None, gates: Sequence[PlaybookGate] = ()
) -> dict[str, Any]:
    """Reject the pending batch without running it. The names are bound per domain by
    `build_graph` (`functools.partial`), the same sets `graph_edge_route_after_agent` routed with."""
    last_ai = cast(AIMessage, state["messages"][-1])
    tool_calls = last_ai.tool_calls or []
    valid_tool_names = offered_tools(state, valid_tool_names, read_only_tool_names)
    refusals = state.get("app_refusals") or {}
    problem = batch_problem(tool_calls, state["messages"], valid_tool_names, gates, refusals)
    if problem is None:  # graph_edge_route_after_agent only routes here for a real problem
        return {}
    if problem == "playbook_gate":
        metrics.agent_playbook_gate_total.labels(playbook=opening_playbook(state["messages"]) or "none").inc()
    else:
        _COUNTERS[problem].inc()
    if problem == "unrunnable_app_write":
        return {"messages": [m for tc in tool_calls for m in reject_tool_calls([tc], refusals.get(tc["id"] or "", _NOT_RUN_BESIDE_A_REFUSAL))]}
    return {"messages": reject_tool_calls(tool_calls, _rejection_reason(problem, tool_calls, valid_tool_names, state["messages"], gates))}
