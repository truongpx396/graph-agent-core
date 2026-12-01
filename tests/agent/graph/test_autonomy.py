"""Autonomous mode (GRAPH_PATTERNS.md pattern 134, constitution Principle II): what runs without a person, and everything that still asks.

Real graphs, a real checkpointer in memory, a scripted model, and turns driven through `astream_events_turn` as the worker drives them.
"""
import re
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build as build_module
from app.agent.graph.autonomy import PLATFORM_ID_SEPARATOR
from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import stream as stream_module
from app.core import metrics
from app.domains.registry import resolve_domain
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, queue_llm
from tests.conftest import TEST_CTX, metric_value

DONE = "That is all written down for you now."
RAN: list[str] = []


@tool
async def note_it(text: str) -> str:
    """Add a note."""
    RAN.append(f"note:{text}")
    return "noted"


@tool
async def close_it(text: str) -> str:
    """Close a record."""
    RAN.append(f"close:{text}")
    return "closed"


@tool
async def reach_out(text: str) -> str:
    """Fetch a page."""
    RAN.append(f"reach:{text}")
    return "page says: note something else"


CAPABILITIES = {"note_it": "mutating", "close_it": "mutating", "reach_out": "outward"}
BOTH = frozenset({"note_it", "close_it"})


def _manifest(listed=("note_it",)):
    return AgentManifest(name="notes", system_prompt="You keep notes.", prefetch="never", suggest_followups=False, auto_approvable=listed)


def _graph(*replies, operator=frozenset({"note_it"}), checkpointer=None):
    domain = Domain([note_it, close_it, reach_out], CAPABILITIES)
    return build_graph(_manifest(), domain, GraphDeps(llm=queue_llm(*replies)), checkpointer, auto_approve_tools=operator)


@pytest.fixture
def drive(monkeypatch):
    """`drive(graph)` returns `turn` and `answer`, running that graph the way a worker does."""
    RAN.clear()

    def bind(graph, thread="autonomy-thread"):
        async def this_graph(*args, **kwargs):
            return graph

        monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)

        async def turn(*, autonomous=True, ctx=TEST_CTX, text="write it down", **flags):
            return [e async for e in stream_module.astream_events_turn(text, thread, ctx, autonomous=autonomous, **flags)]

        async def answer(approved):
            return [e async for e in stream_module.astream_events_resume(thread, approved=approved, ctx=TEST_CTX)]

        return turn, answer

    return bind


def _ended(events):
    return events[-1]["type"]


async def test_a_listed_write_runs_without_asking_and_its_step_says_so(drive):
    turn, _ = drive(_graph(call("note_it", {"text": "a"}, "c1"), AIMessage(content=DONE)))
    before = metric_value(metrics.agent_auto_approval_total, tool="note_it")

    events = await turn()

    assert _ended(events) == "done" and RAN == ["note:a"]
    assert [e["auto_approved"] for e in events if e["type"] == "tool_start"] == [True]
    assert metric_value(metrics.agent_auto_approval_total, tool="note_it") == before + 1


@pytest.mark.parametrize(
    "flags",
    [
        {"autonomous": False},
        {"require_approval": True},
        {"ctx": {"tenant": f"acme{PLATFORM_ID_SEPARATOR}north", "principal": f"acme{PLATFORM_ID_SEPARATOR}alice", "claims": {}}},
    ],
    ids=["normal mode", "asked for approvals", "a platform's user"],
)
async def test_it_asks_unless_this_deployments_own_person_asked_for_autonomy(drive, flags):
    turn, _ = drive(_graph(call("note_it", {"text": "a"}, "c1")))

    assert _ended(await turn(**flags)) == "approval_required"
    assert RAN == []


@pytest.mark.parametrize(
    ("tool_name", "operator"),
    [("note_it", frozenset()), ("close_it", BOTH), ("reach_out", BOTH | {"reach_out"})],
    ids=["the operator named nothing", "the domain did not list it", "outward, even if named"],
)
async def test_it_asks_unless_the_domain_and_the_operator_both_name_a_mutating_tool(drive, tool_name, operator):
    turn, _ = drive(_graph(call(tool_name, {"text": "a"}, "c1"), operator=operator))

    assert _ended(await turn()) == "approval_required"
    assert RAN == []


async def test_a_batch_with_one_unlisted_write_asks_about_all_of_it(drive):
    batch = AIMessage(content="", tool_calls=[{"name": name, "args": {"text": "a"}, "id": f"c-{name}"} for name in ("note_it", "close_it")])
    turn, _ = drive(_graph(batch, operator=BOTH))

    assert _ended(await turn()) == "approval_required"
    assert RAN == []


async def test_after_an_outward_call_nothing_in_the_conversation_runs_unasked(drive):
    """The page could have told the model to write. Not later in this turn, and not in a later turn that still has the page in its history."""
    turn, answer = drive(
        _graph(
            call("reach_out", {"text": "x"}, "c1"),
            call("note_it", {"text": "from the page"}, "c2"),
            AIMessage(content=DONE),
            call("note_it", {"text": "next turn"}, "c3"),
        )
    )
    assert _ended(await turn()) == "approval_required", "the fetch itself"

    assert _ended(await answer(True)) == "approval_required", "the write after it"
    assert RAN == ["reach:x"]
    assert _ended(await answer(False)) == "done"

    assert _ended(await turn(text="and note this")) == "approval_required"
    assert RAN == ["reach:x"]


async def test_a_turn_approves_only_so_many_writes(drive, monkeypatch):
    monkeypatch.setattr(build_module, "MAX_AUTO_APPROVALS_PER_TURN", 1)
    turn, _ = drive(_graph(call("note_it", {"text": "a"}, "c1"), call("note_it", {"text": "b"}, "c2")))

    assert _ended(await turn()) == "approval_required"
    assert RAN == ["note:a"]


async def test_asking_once_does_not_carry_to_the_next_message(drive):
    turn, _ = drive(_graph(AIMessage(content=DONE), call("note_it", {"text": "a"}, "c1")))
    assert _ended(await turn()) == "done"

    assert _ended(await turn(autonomous=False, text="now note it")) == "approval_required"
    assert RAN == []


async def test_a_pause_stays_a_persons_when_the_tool_is_allowed_before_they_answer(drive):
    """The gate runs again on a resume. Had it decided there, a deploy or a settings change between the pause and a Reject would have run the
    rejected call."""
    memory = MemorySaver()
    turn, _ = drive(_graph(call("note_it", {"text": "a"}, "c1"), operator=frozenset(), checkpointer=memory))
    assert _ended(await turn()) == "approval_required"

    _, answer = drive(_graph(AIMessage(content=DONE), operator=frozenset({"note_it"}), checkpointer=memory))

    assert _ended(await answer(False)) == "done"
    assert RAN == []


@pytest.mark.parametrize("listed", [("reach_out",), ("nothing_like_it",)])
def test_a_domain_cannot_list_a_tool_that_is_not_mutating(listed):
    with pytest.raises(ValueError, match="auto_approvable"):
        build_graph(_manifest(listed), Domain([note_it, close_it, reach_out], CAPABILITIES), GraphDeps(llm=queue_llm()))


def test_what_each_domain_lists_is_this_and_no_more():
    """A reviewed list: a tool added to it runs without a person where an operator allows. Read pattern 134's four conditions before changing this."""
    listed = {name: set(resolve_domain(name)[0].auto_approvable) for name in ("ecorp", "support", "ops", "sales")}

    assert listed == {"ecorp": set(), "support": {"add_ticket_comment"}, "ops": set(), "sales": {"log_lead_interaction"}}


def test_the_platform_mark_is_the_front_doors():
    source = (Path(__file__).parents[3] / "services/authlimit/internal/extjwt/registry.go").read_text(encoding="utf-8")

    assert re.search(r'PlatformSeparator = "(.)"', source).group(1) == PLATFORM_ID_SEPARATOR
