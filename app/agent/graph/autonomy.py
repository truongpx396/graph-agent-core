"""Autonomous mode: which calls `human_approval` may approve itself (GRAPH_PATTERNS.md pattern 134, specs/028, constitution Principle II).

Decided ONCE, by `agent`, when the model asks for the calls, and checkpointed with them (`State.auto_approved_calls`). The gate never recomputes
it: that node runs again on a resume, so a decision made there, after a deploy or a settings change, could run a call the person just rejected.
Everything here fails towards asking.
"""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, ToolCall

from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.messages import last_human_message
from app.agent.graph.state import State
from app.core.security import SecurityCtx

# What the front door puts into a registered platform's tenant and person ids, and refuses in anyone else's (specs/026; a test holds it equal to
# the front door's own constant).
PLATFORM_ID_SEPARATOR = "~"


def may_ask_for_autonomy(ctx: SecurityCtx, *, require_approval: bool, read_only: bool) -> bool:
    """Whether a turn can be autonomous at all. Not for a platform's user: the mode is for a person of this deployment (Principle II)."""
    platform = any(PLATFORM_ID_SEPARATOR in value for value in (ctx["tenant"], ctx["principal"]))
    return not (require_approval or read_only or platform)


def auto_approvable_tools(
    listed: Sequence[str], capabilities: Mapping[str, str], offered: frozenset[str], operator: frozenset[str], connected: frozenset[str] = frozenset()
) -> frozenset[str]:
    """What runs without a person in one domain: listed by the domain AND named by the operator. A listed tool that is not `mutating` stops the
    build, so no domain can list an outward one by mistake, and so does a connected-app tool (`connected`): it acts as a person, through their own
    account, and every one of its writes waits for that person (specs/038 FR-030)."""
    wrong = sorted(name for name in listed if tool_capability(name, capabilities) != "mutating")
    if wrong:
        raise ValueError(f"auto_approvable may only name `mutating` tools, got: {', '.join(wrong)}")
    acting_as_someone = sorted(set(listed) & connected)
    if acting_as_someone:
        raise ValueError(f"auto_approvable may not name a connected-app tool, got: {', '.join(acting_as_someone)}")
    return frozenset(listed) & offered & operator


@dataclass(frozen=True)
class AutonomyPolicy:
    tools: frozenset[str]
    capabilities: Mapping[str, str]
    known_tools: frozenset[str]
    max_per_turn: int

    def plan(self, state: State, calls: Sequence[ToolCall]) -> dict[str, Any]:
        """The State keys `agent` writes beside its reply. `state` is the state BEFORE that reply."""
        reached = bool(state.get("reached_outside")) or self._reaches_outside(state, calls)
        used = state.get("auto_approval_count", 0)
        writes = [call for call in calls if tool_capability(call["name"], self.capabilities) != "read_only"]
        question = last_human_message(state["messages"])
        # The id of the one question the person asked this for: a flag left over from an earlier turn matches no later one.
        asked = question is not None and question.id is not None and state.get("autonomous_message_id") == question.id
        approved = (
            bool(writes)
            and asked
            and not reached
            and all(call["name"] in self.tools and call["id"] for call in writes)
            and used + len(writes) <= self.max_per_turn
        )
        return {
            "auto_approved_calls": [call["id"] for call in calls] if approved else [],
            "auto_approval_count": used + len(writes) if approved else used,
            "reached_outside": reached,
        }

    def _reaches_outside(self, state: State, calls: Sequence[ToolCall]) -> bool:
        """Any `outward` call in this reply or still in the conversation. Only real tools: an invented name never ran. The history is read as well
        as the flag, for a thread older than the flag."""
        earlier = [call for message in state["messages"] if isinstance(message, AIMessage) for call in message.tool_calls]
        return any(
            call["name"] in self.known_tools and tool_capability(call["name"], self.capabilities) == "outward" for call in [*earlier, *calls]
        )
