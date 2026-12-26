"""Human-in-the-loop pause/resume: `make_graph_node_human_approval` / `graph_edge_route_after_human_approval` (the
opt-in-or-mandatory approval gate, GRAPH_PATTERNS.md pattern 8/15/36) and
`resumability_error_async` / `_resumability_error_from_state` / `CANCEL_SENTINEL` (safety checks
before resuming a paused thread, pattern 16/36).

The node is built from the function that pauses the graph, `langgraph.types.interrupt` by default
(`GraphDeps.interrupt` overrides it). A test that wants an approval decision without driving a real
pause passes a stand-in there; nothing patches a module attribute.
"""
import functools
import logging
from collections.abc import Callable, Mapping
from typing import Any, Literal, cast

from langchain_core.messages import AIMessage, ToolCall
from langchain_core.runnables import RunnableConfig
from langgraph.types import StateSnapshot

from app.agent.graph.app_accounts import approvable_by, shown_calls
from app.agent.graph.messages import (
    CANCELLED_BY_REQUEST,
    REJECTED_BY_REVIEWER,
    reject_tool_calls,
)
from app.agent.graph.state import STATE_SCHEMA_VERSION, AgentGraph, State
from app.agent.graph.tool_display import approval_request
from app.core import metrics

logger = logging.getLogger(__name__)


def _resumability_error_from_state(state: StateSnapshot) -> str | None:
    """The actual check, factored out of graph/config-fetching so
    `resumability_error_async` stays a thin `aget_state` wrapper. See `resumability_error_async` for the two failure modes this distinguishes.

    `state.next` ALONE does not mean "paused" — verified against a real
    race: it's truthy for any checkpoint written mid-run, not just one
    suspended at interrupt(). Trusting only `state.next` let a concurrent
    `Command(resume=...)`/cancel (pattern 43's `/chat/cancel`/
    `/chat/resume`, which can legitimately race an actively-streaming
    turn) start a SECOND, competing Pregel execution against the same
    checkpoint — reproduced directly: the second call drove the turn to
    completion silently while the first caller's `astream_events()` got no
    further tokens, and an unrelated resume value got consumed as ordinary
    input with no exception raised. Checking `state.tasks[i].interrupts`
    (the same signal `_run_graph_stream` reads for its `approval_required`
    event) is what actually distinguishes "paused" from "still running".
    """
    if not state.next or not any(task.interrupts for task in state.tasks):
        metrics.agent_checkpoint_issue_total.labels(reason="checkpoint_lost").inc()
        return (
            "checkpoint_lost: no paused run found for this thread — it may "
            "have completed, never existed, its checkpoint was lost, or "
            "it's still actively running (not yet paused at an approval gate)."
        )
    paused_schema = state.values.get("state_schema_version")
    if paused_schema != STATE_SCHEMA_VERSION:
        metrics.agent_checkpoint_issue_total.labels(
            reason="checkpoint_incompatible"
        ).inc()
        return (
            f"checkpoint_incompatible: paused under state_schema_version "
            f"{paused_schema!r}, this build is {STATE_SCHEMA_VERSION!r} — "
            "refusing to resume into a possibly different topology."
        )
    return None


async def resumability_error_async(graph: AgentGraph, config: RunnableConfig) -> str | None:
    """Check before every Command(resume=...): never resume blindly. Returns None if safe, else a human-readable
    reason (and increments `agent_checkpoint_issue_total`).

    ASYNC ONLY: the sole caller, `astream_events_resume`, runs on the checkpointer's own event loop, where
    only `graph.aget_state` (not the sync accessor) is safe.

    Two failure modes:
    - **checkpoint_lost**: no paused run for this thread (`state.next` is empty): wrong thread id, a run
      already past the pause, or a lost or corrupt checkpoint. Catches a `Command(resume=...)` against nothing
      pending.
    - **checkpoint_incompatible**: the checkpoint's `state_schema_version` differs from this build's. A
      renamed State key, removed node or reordered edge could fail silently on resume, so resuming into a
      possibly different topology is refused. A differing `graph_version` (build SHA) alone is NOT an error:
      ordinary deploys change it without touching `STATE_SCHEMA_VERSION` (see that constant's docstring for
      the bump discipline).
    """
    return _resumability_error_from_state(await graph.aget_state(config))


def paused_request(state: StateSnapshot) -> dict[str, Any] | None:
    """What a state parked at a human_approval interrupt asked the person (its `tool_calls`, its `approval_id`, ...), or None when it is not parked."""
    if not state.next or not any(task.interrupts for task in state.tasks):
        return None
    asked: dict[str, Any] = next((intr.value for task in state.tasks for intr in task.interrupts), {})
    return asked


async def paused_approval_async(graph: AgentGraph, config: RunnableConfig) -> dict[str, Any] | None:
    """Is `config`'s thread parked at a real human_approval interrupt? Returns `None` if not (the common case),
    else `{"tool_calls": [...], "resumable": bool, "approval_id": str | None, "items": [...], "approvable_by": {...} | None}`. A pause checkpointed by an older build has no
    identity and no items.

    Two callers need the same shape for opposite reasons:
    - `astream_events_turn` (runtime/stream.py), before a BRAND-NEW turn, so a fresh message can't silently
      blow past a pending approval: LangGraph's `.astream(new_input, config)` restarts from `__start__` and
      never revisits an unresumed interrupted task, leaving its `tool_calls` dangling with no `ToolMessage`
      forever (verified on a real paused thread). `resumable=True` means "safe to auto-cancel via `cancel_run`
      first"; `False` means the checkpoint is schema-incompatible, so even cancelling can't cleanly resume
      into it.
    - `GET /chat/sessions/{thread_id}/pending_approval` (app/adapters/inbound/api/routers/chat.py), when the session switcher
      loads a thread, so returning to a paused conversation re-shows the approve/reject UI instead of looking
      idle (the web UI's `activeTurn` is in-memory JS state that a reload never repopulates).

    Deliberately NOT `resumability_error_async`: that increments
    `agent_checkpoint_issue_total{reason="checkpoint_lost"}` on "nothing pending", the overwhelmingly common
    result here, which would drown that metric's real signal (someone tried to resume or cancel a thread that
    wasn't paused).
    """
    state = await graph.aget_state(config)
    asked = paused_request(state)
    if asked is None:
        return None
    tool_calls: list[ToolCall] = asked.get("tool_calls", [])
    return {
        "tool_calls": tool_calls,
        "resumable": _resumability_error_from_state(state) is None,
        "approval_id": asked.get("approval_id"),
        "items": asked.get("items", []),
        "approvable_by": asked.get("approvable_by"),  # whose answer it needs (app_accounts.approvable_by); None: any approver's
        "requested_at": state.created_at,  # when the pause was checkpointed
    }


# What a pause tells a client besides its calls, each present only when the pause has it (an older build's pause has none of them).
PAUSE_FACTS = ("approval_id", "items", "approvable_by")

CANCEL_SENTINEL = "cancelled"  # app/agent/runtime/stream.py::cancel_run resumes a paused run with this value


# What a pause carries when no domain was bound (a test building the node alone): every call unknown, so every call is treated as outward.
_UNBOUND_FACTS: Callable[[list[ToolCall]], dict[str, Any]] = functools.partial(approval_request, capabilities={}, display={})


def _record_auto_approval(tool_calls: list[ToolCall], items: list[dict[str, Any]]) -> None:
    """Every write nobody was asked about is counted and logged (Principle II). Names and ids only: never arguments."""
    writes = {item["call_id"] for item in items if item["tier"] != "read_only"}
    for call in tool_calls:
        if call["id"] in writes:
            metrics.agent_auto_approval_total.labels(tool=call["name"]).inc()
            logger.info("auto_approved", extra={"tool": call["name"], "tool_call_id": call["id"]})


def make_graph_node_human_approval(
    interrupt_fn: Callable[[Any], Any],
    facts: Callable[[list[ToolCall]], dict[str, Any]] = _UNBOUND_FACTS,
    connected_writes: Mapping[str, str] | None = None,
) -> Callable[[State], dict[str, Any]]:
    """Factory over the function that pauses the graph (see the module docstring) and the one that says what the pause asks about
    (`tool_display.approval_request`, bound to the domain by `build_graph`). `connected_writes` (tool name -> app) are the connected-app writes:
    the pause shows each with the account `agent` recorded for it (`app_accounts.shown_calls`), so the card and the approval id carry it."""

    def graph_node_human_approval(state: State) -> dict[str, Any]:
        """Pause the graph and ask a human to approve pending tool calls.

        `interrupt()` suspends execution here; the caller resumes with
        `graph.invoke(Command(resume=True_or_False_or_"cancelled"), config)`,
        at which point this node continues with that value. Three outcomes,
        not two (pattern 36): approved, rejected (model sees a ToolMessage
        and can react), and CANCELLED (`runtime/stream.py::cancel_run`) — a
        caller-initiated abort, deliberately distinct from rejection:
        `graph_edge_route_after_human_approval` sends a cancelled run straight to `__end__`,
        never back to `agent`.
        """
        last_ai = cast(AIMessage, state["messages"][-1])
        tool_calls = last_ai.tool_calls or []
        # Autonomous mode (pattern 134): `agent` decided when it asked for these calls. Nothing is recomputed here, so a resume, which runs this
        # node again, reads the same answer and a batch that paused stays one a person decides.
        planned = set(state.get("auto_approved_calls") or ())
        if tool_calls and all(tc["id"] in planned for tc in tool_calls):
            _record_auto_approval(tool_calls, facts(tool_calls)["items"])
            return {"approved": True}
        accounts = state.get("app_accounts") or {}
        shown = shown_calls(tool_calls, connected_writes, accounts) if connected_writes else tool_calls
        only = approvable_by(tool_calls, accounts)
        decision = interrupt_fn(
            {
                "action": "approve_tool_calls",
                "tool_calls": [{"name": tc["name"], "args": tc["args"]} for tc in shown],
                **facts(shown),
                # Only when somebody's own account is behind a call: any other pause looks as it always did.
                **({"approvable_by": only} if only else {}),
            }
        )
        if decision == CANCEL_SENTINEL:
            metrics.agent_human_approval_total.labels(decision="cancelled").inc()
            rejections = reject_tool_calls(tool_calls, CANCELLED_BY_REQUEST)
            return {"messages": rejections, "approved": False, "cancelled": True}
        if decision:
            metrics.agent_human_approval_total.labels(decision="approved").inc()
            return {"approved": True}
        metrics.agent_human_approval_total.labels(decision="rejected").inc()
        rejections = reject_tool_calls(tool_calls, REJECTED_BY_REVIEWER)
        return {"messages": rejections, "approved": False}

    return graph_node_human_approval


def graph_edge_route_after_human_approval(state: State) -> Literal["tools", "agent", "__end__"]:
    if state.get("cancelled"):
        # Cancellation ends the run outright — never back to `agent`, since
        # that would give the model a chance to react to a caller-initiated
        # abort rather than real feedback (pattern 36).
        return "__end__"
    return "tools" if state.get("approved") else "agent"
