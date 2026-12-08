"""An answer keeps what it showed while it ran, so a reopened conversation shows the same steps, "Worked for" line and usage footer (CHANNEL_PATTERNS.md 167).

Before this, a conversation opened again showed each answer's text and nothing else: the steps and the usage line lived only in the page that watched the turn."""
import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agent.graph.build import GraphDeps
from app.agent.runtime import stream as stream_module
from app.agent.runtime.trails import TurnTrail, merged, trails_by_message
from app.core import metrics
from app.ports.outbound.domains import AgentManifest
from app.ports.outbound.sessions import session_store
from tests.agent.fakes import Domain, queue_llm
from tests.conftest import TEST_CTX, metric_value
from tests.ecorp import build_graph
from tests.fakes.sessions import InMemorySessionStore

THREAD = "trail-1"
TENANT = TEST_CTX["tenant"]
ANSWER = "Here is the answer you asked me for just now."
READ = AIMessage(content="", tool_calls=[{"name": "look_up", "args": {"query": "order 5521"}, "id": "r1"}])
WRITE = AIMessage(content="", tool_calls=[{"name": "save_note", "args": {"text": "x"}, "id": "w1"}])


@pytest.fixture(autouse=True)
def sessions():
    with session_store.overriding(InMemorySessionStore()):
        yield


def _graph(monkeypatch, *answers):
    @tool
    async def look_up(query: str) -> str:
        """Look something up."""
        return "found it"

    @tool
    async def save_note(text: str) -> str:
        """Save a note."""
        return "saved"

    manifest = AgentManifest(name="notes", system_prompt="You keep notes.", prefetch="never", suggest_followups=False)
    tools = Domain([look_up, save_note], {"look_up": "read_only", "save_note": "mutating"})
    graph = build_graph(GraphDeps(llm=queue_llm(*answers), cache_get=_never), manifest=manifest, domain=tools)

    async def this_graph(*args, **kwargs):
        return graph

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)


async def _never(*args, **kwargs):
    return None


async def _events(run):
    return [event async for event in run]


def _shown(events):
    """The steps as the page put them together from the events, in the trail's words."""
    starts = [event for event in events if event["type"] == "tool_start"]
    ends = {event["call_id"]: event for event in events if event["type"] == "tool_end"}
    return [(start["call_id"], start["label"], start["tier"], ends[start["call_id"]]["outcome"], ends[start["call_id"]]["duration_ms"]) for start in starts]


def _kept(trail):
    return [(step["call_id"], step["label"], step["tier"], step["outcome"], step["duration_ms"]) for step in trail["steps"]]


async def test_an_answer_keeps_the_steps_and_the_usage_line_the_page_was_shown(monkeypatch, answer_trail_sink):
    _graph(monkeypatch, READ, AIMessage(content=ANSWER))

    events = await _events(stream_module.astream_events_turn("where is order 5521?", THREAD, TEST_CTX))

    done = events[-1]
    assert done["type"] == "done" and done["message_id"]
    trail = (await answer_trail_sink.trails(TENANT, THREAD))[done["message_id"]]
    assert _kept(trail) == _shown(events) and [step[0] for step in _kept(trail)] == ["r1"]
    assert trail["usage"] == next(event for event in events if event["type"] == "usage")
    assert trail["worked_ms"] >= 0
    assert "args" not in trail["steps"][0], "what a call was about is its subject, never its raw arguments"
    assert answer_trail_sink.open_trail(TENANT, THREAD) is None


async def test_a_turn_that_paused_for_approval_keeps_the_steps_before_and_after_the_pause_under_its_answer(monkeypatch, answer_trail_sink):
    _graph(monkeypatch, READ, WRITE, AIMessage(content=ANSWER))

    before = await _events(stream_module.astream_events_turn("note what you find", THREAD, TEST_CTX))
    assert before[-1]["type"] == "approval_required"
    assert _kept(answer_trail_sink.open_trail(TENANT, THREAD)) == _shown(before), "the steps before the pause wait for the resume"

    after = await _events(stream_module.astream_events_resume(THREAD, approved=True, ctx=TEST_CTX))

    assert after[-1]["type"] == "done"
    trail = (await answer_trail_sink.trails(TENANT, THREAD))[after[-1]["message_id"]]
    assert _kept(trail) == _shown(before) + _shown(after) and [step[0] for step in _kept(trail)] == ["r1", "w1"]
    assert trail["usage"] == next(event for event in after if event["type"] == "usage"), "the usage event after the resume counts the whole turn"
    assert answer_trail_sink.open_trail(TENANT, THREAD) is None


async def test_a_new_turn_does_not_take_the_steps_of_a_pause_that_was_cancelled(monkeypatch, answer_trail_sink):
    _graph(monkeypatch, READ, WRITE, AIMessage(content=ANSWER))
    assert (await _events(stream_module.astream_events_turn("note what you find", THREAD, TEST_CTX)))[-1]["type"] == "approval_required"
    assert await stream_module.cancel_run(THREAD, TEST_CTX) is True

    events = await _events(stream_module.astream_events_turn("never mind, just answer", THREAD, TEST_CTX))

    trail = (await answer_trail_sink.trails(TENANT, THREAD))[events[-1]["message_id"]]
    assert trail["steps"] == [], "r1 belonged to the cancelled turn"
    assert answer_trail_sink.open_trail(TENANT, THREAD) is None


async def test_a_store_that_cannot_be_reached_costs_the_trail_and_not_the_answer(monkeypatch, answer_trail_sink):
    _graph(monkeypatch, READ, AIMessage(content=ANSWER))
    answer_trail_sink.fail = ConnectionError("appdata is unreachable")
    before = metric_value(metrics.agent_answer_trail_failed_total, op="keep")

    events = await _events(stream_module.astream_events_turn("where is order 5521?", THREAD, TEST_CTX))

    assert events[-1]["type"] == "done" and ANSWER in "".join(event.get("content", "") for event in events if event["type"] == "token")
    assert metric_value(metrics.agent_answer_trail_failed_total, op="keep") == before + 1


async def test_trails_that_cannot_be_read_leave_the_conversation_readable(answer_trail_sink):
    answer_trail_sink.fail = ConnectionError("appdata is unreachable")
    before = metric_value(metrics.agent_answer_trail_failed_total, op="read")

    assert await trails_by_message(TEST_CTX, THREAD) == {}
    assert metric_value(metrics.agent_answer_trail_failed_total, op="read") == before + 1


def test_a_step_is_paired_with_its_end_by_call_id_and_by_whose_it_is():
    trail = TurnTrail()
    for parent in ("d1", "d2"):  # two runs of one specialist: their calls can share an id
        trail.see({"type": "tool_start", "tool": "search_docs", "call_id": "s1", "label": "Search", "subagent": "researcher", "parent_call_id": parent})
    trail.see({"type": "tool_end", "tool": "search_docs", "call_id": "s1", "parent_call_id": "d2", "outcome": "refused", "duration_ms": 7})
    trail.see({"type": "usage", "model": "m", "model_calls": 1})

    first, second = trail.record()["steps"]

    assert (second["outcome"], second["duration_ms"]) == ("refused", 7)
    assert first["outcome"] == "error", "a call with no end did not finish: never kept as running, nor as done"
    assert trail.record()["usage"] == {"type": "usage", "model": "m", "model_calls": 1}


def test_a_turn_over_a_pause_adds_its_times_and_keeps_the_usage_of_the_run_that_ended_it():
    earlier = {"steps": [{"call_id": "r1"}], "worked_ms": 40, "usage": None}
    later = {"steps": [{"call_id": "w1"}], "worked_ms": 60, "usage": {"type": "usage", "model_calls": 3}}

    assert merged(earlier, later) == {"steps": [{"call_id": "r1"}, {"call_id": "w1"}], "worked_ms": 100, "usage": {"type": "usage", "model_calls": 3}}
    assert merged(None, later) is later
