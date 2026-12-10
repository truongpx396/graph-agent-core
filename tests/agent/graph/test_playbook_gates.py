"""A system run's playbook keeps a rule in code (specs/037): a call it forbids is refused before a person is shown it, and the model is told why.

The unit parts are pure (`ran_calls`, `gate_refusal`, `batch_problem`); the last tests run a real graph with a scripted model, which does what a model may do: propose
the write anyway.
"""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph.build import GraphDeps
from app.agent.graph.hitl import paused_approval_async
from app.agent.graph.messages import REJECTED_BY_REVIEWER, reject_tool_calls
from app.agent.graph.playbook_gates import gate_refusal, opening_playbook, ran_calls
from app.agent.graph.routing import graph_edge_route_after_agent
from app.agent.graph.tool_guards import batch_problem, graph_node_tool_batch_guard
from app.core import metrics
from app.core.system_runs import first_message
from app.ports.outbound.domains import AgentManifest, PlaybookGate
from tests.agent.fakes import Domain, call, cfg, orphan_tool_call_ids, queue_llm
from tests.conftest import metric_value as _count
from tests.ecorp import build_graph

OPENING = HumanMessage(content=first_message("triage", "m1", ("urgent",)))
RAN: list[str] = []


def _verdict_is_ok(ran):
    verdict = ran.get("decide", {}).get("answer")
    if verdict is None:
        return "Decide first."
    return None if verdict == "yes" else f"Your answer was {verdict!r}: no write."


GATE = PlaybookGate("triage", frozenset({"write"}), _verdict_is_ok)


@tool
async def decide(answer: str) -> str:
    """Record the decision."""
    return f"decided {answer}"


@tool
async def write(thing: str) -> str:
    """Write the thing."""
    RAN.append(thing)
    return "written"


def _graph(*replies, gates=(GATE,), **kwargs):
    domain = Domain([decide, write], {"decide": "read_only", "write": "mutating"})
    manifest = AgentManifest(name="shelf", system_prompt="You triage.", prefetch="never", suggest_followups=False, playbook_gates=tuple(gates))
    return build_graph(GraphDeps(llm=queue_llm(*replies)), manifest=manifest, domain=domain, checkpointer=MemorySaver(), **kwargs)


def _tc(name, call_id, **args):
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def _ran(name, call_id, **args):
    return [AIMessage(content="", tool_calls=[_tc(name, call_id, **args)]), ToolMessage(content="ok", tool_call_id=call_id, name=name)]


# --- the pure parts -----------------------------------------------------------------------------------------------------------------------------------


def test_the_opening_playbook_is_the_one_a_system_run_was_started_for_and_a_chat_has_none():
    assert opening_playbook([OPENING, AIMessage(content="x")]) == "triage"
    assert opening_playbook([HumanMessage(content="hello")]) is None


def test_a_call_counts_as_one_that_ran_only_with_a_result_that_is_not_a_refusal_a_decline_or_an_error():
    pending = AIMessage(content="", tool_calls=[_tc("decide", "c9", answer="yes")])  # no result yet: the batch being judged
    declined = reject_tool_calls([_tc("decide", "c2")], REJECTED_BY_REVIEWER)
    failed = ToolMessage(content="Error", tool_call_id="c3", name="decide", status="error")
    messages = [
        OPENING,
        AIMessage(content="", tool_calls=[_tc("decide", "c2", answer="no"), _tc("decide", "c3", answer="no")]),
        *declined,
        failed,
        pending,
    ]

    assert ran_calls(messages) == {}


def test_the_latest_call_of_a_tool_that_ran_is_the_one_on_record():
    messages = [OPENING, *_ran("decide", "c1", answer="no"), *_ran("decide", "c2", answer="yes"), *_ran("other", "c3", x=1)]

    assert ran_calls(messages) == {"decide": {"answer": "yes"}, "other": {"x": 1}}


def test_a_gate_judges_only_its_own_playbooks_run_and_only_a_batch_that_holds_its_tools():
    batch = [_tc("write", "c5", thing="x")]
    run = [OPENING, *_ran("decide", "c1", answer="no")]

    assert gate_refusal(batch, run, [GATE]) == "Your answer was 'no': no write."
    assert gate_refusal(batch, run, []) is None, "no gates: nothing to judge"
    assert gate_refusal([_tc("decide", "c6", answer="yes")], run, [GATE]) is None, "a batch without a gated tool"
    assert gate_refusal(batch, [HumanMessage(content="please write x")], [GATE]) is None, "a chat follows no playbook"
    other = HumanMessage(content=first_message("another-playbook", "m1", ()))
    assert gate_refusal(batch, [other, *run[1:]], [GATE]) is None, "another playbook's run"
    assert gate_refusal(batch, [OPENING, *_ran("decide", "c1", answer="yes")], [GATE]) is None, "the check lets it through"


def test_the_gate_is_a_batch_problem_after_the_other_three_so_a_malformed_batch_is_still_told_so_first():
    run = [OPENING, AIMessage(content="", tool_calls=[_tc("write", "c1", thing="x")])]
    assert batch_problem(run[-1].tool_calls, run, frozenset({"write", "decide"}), [GATE]) == "playbook_gate"
    assert batch_problem(run[-1].tool_calls, run, frozenset({"write", "decide"})) is None, "a graph with no gates is as before"
    invented = [OPENING, AIMessage(content="", tool_calls=[_tc("wirte", "c1", thing="x")])]
    assert batch_problem(invented[-1].tool_calls, invented, frozenset({"write", "decide"}), [GATE]) == "invalid_tool_call"


def test_the_guard_node_answers_every_call_of_the_batch_with_the_reason_and_counts_it_by_playbook():
    before = _count(metrics.agent_playbook_gate_total, playbook="triage")
    batch = AIMessage(content="", tool_calls=[_tc("write", "c1", thing="x"), _tc("decide", "c2", answer="yes")])

    update = graph_node_tool_batch_guard({"messages": [OPENING, batch]}, frozenset({"write", "decide"}), None, [GATE])

    assert [(m.tool_call_id, m.content) for m in update["messages"]] == [("c1", "Decide first."), ("c2", "Decide first.")]
    assert _count(metrics.agent_playbook_gate_total, playbook="triage") == before + 1


def test_the_router_sends_a_gated_batch_to_the_guard_and_a_permitted_one_on_to_approval():
    domain = {"write": "mutating", "decide": "read_only"}
    names = frozenset(domain)
    refused = {"iterations": 1, "messages": [OPENING, AIMessage(content="", tool_calls=[_tc("write", "c1", thing="x")])]}
    allowed = {"iterations": 3, "messages": [OPENING, *_ran("decide", "c1", answer="yes"), AIMessage(content="", tool_calls=[_tc("write", "c2", thing="x")])]}

    assert graph_edge_route_after_agent(refused, domain, names, gates=[GATE]) == "tool_batch_guard"
    assert graph_edge_route_after_agent(allowed, domain, names, gates=[GATE]) == "human_approval", "what a gate allows still waits for a person"


# --- a real graph -------------------------------------------------------------------------------------------------------------------------------------


async def test_a_write_proposed_before_the_decision_is_refused_without_a_pause_and_runs_only_once_the_decision_allows_it():
    RAN.clear()
    graph = _graph(
        call("write", {"thing": "too soon"}, "w1"),
        call("decide", {"answer": "yes"}, "d1"),
        call("write", {"thing": "now"}, "w2"),
    )
    config = cfg()

    state = await graph.ainvoke({"messages": [OPENING], "require_approval": False}, config)

    assert RAN == [], "nothing ran: the second write waits for a person, the first was never offered to one"
    paused = await paused_approval_async(graph, config)
    assert paused is not None and [c["args"] for c in paused["tool_calls"]] == [{"thing": "now"}], "only the write the decision allows reached a person"
    refused = next(m for m in state["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "w1")
    assert refused.content == "Decide first." and refused.artifact == "not_run"
    assert orphan_tool_call_ids(state["messages"]) == ["w2"], "the refused call was answered; the one in the pause is the only one waiting"


async def test_a_write_the_recorded_decision_forbids_is_refused_every_time_and_never_reaches_a_person():
    RAN.clear()
    graph = _graph(
        call("decide", {"answer": "no"}, "d1"),
        call("write", {"thing": "anyway"}, "w1"),
        AIMessage(content="No write was needed: the answer was no."),
    )
    config = cfg()

    state = await graph.ainvoke({"messages": [OPENING], "require_approval": False}, config)

    assert RAN == [] and await paused_approval_async(graph, config) is None
    assert any(isinstance(m, ToolMessage) and m.content == "Your answer was 'no': no write." for m in state["messages"])
    assert state["messages"][-1].content == "No write was needed: the answer was no."


async def test_a_chat_that_follows_no_playbook_is_not_gated():
    graph = _graph(call("write", {"thing": "x"}, "w1"))
    config = cfg()

    await graph.ainvoke({"messages": [HumanMessage(content="please write x")], "require_approval": False}, config)

    paused = await paused_approval_async(graph, config)
    assert paused is not None and paused["tool_calls"][0]["name"] == "write"
