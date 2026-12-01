"""`/compact` (GRAPH_PATTERNS.md pattern 133): earlier turns are summarized on request, and anything short of a usable summary changes nothing.

Driven as test_cancelled_turn.py drives a stop: a hermetic graph with a real (in-memory) checkpointer, because what is under test is the thread.
"""
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agent.cost import usage_events
from app.agent.graph.build import GraphDeps
from app.agent.graph.messages import COMPACTION_MARKER_KEY
from app.agent.graph.state import MAX_HISTORY_SUMMARY_CHARS
from app.agent.runtime import compact as compact_module
from app.agent.runtime import core as agent_module
from app.agent.runtime import stream as stream_module
from app.agent.runtime.reclaimed_turn import last_turn_messages, turn_already_completed
from app.core import metrics
from app.core.errors import ErrorCode, ErrorEnvelope
from tests.agent.fakes import queue_llm
from tests.conftest import TEST_CTX
from tests.conftest import metric_value as _count
from tests.ecorp import build_graph

_ANSWERS = ["The first answer, long enough to stand.", "The second answer, long enough to stand.", "The third answer, long enough to stand."]


def _graph_and_thread(monkeypatch, *replies):
    graph = build_graph(GraphDeps(llm=queue_llm(*(AIMessage(content=reply) for reply in replies))), checkpointer=MemorySaver())

    async def fake_init_graph_async():
        return graph

    monkeypatch.setattr(agent_module, "init_graph_async", fake_init_graph_async)
    return graph, str(uuid.uuid4())


async def _say(thread, *texts):
    for text in texts:
        events = [e async for e in stream_module.astream_events_turn(text, thread, TEST_CTX)]
        assert events[-1]["type"] == "done", events[-1]


async def _compact(thread, **kwargs):
    return [e async for e in compact_module.astream_events_compact(thread, TEST_CTX, **kwargs)]


async def _state(graph, thread):
    return await graph.aget_state({"configurable": {"thread_id": thread}})


def _said(messages):
    return [m.content for m in messages if isinstance(m, (HumanMessage, AIMessage))]


async def test_earlier_turns_become_a_summary_and_the_latest_exchange_stays_word_for_word(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], "They asked about the first thing.")
    await _say(thread, "What is the first thing?", "And the second thing?")
    before = _count(metrics.agent_compact_requests_total, outcome="compacted")

    events = await _compact(thread)

    assert [e["type"] for e in events] == ["compacted", "system_note", "done"]
    assert "1 earlier turn." in events[1]["content"]
    state = await _state(graph, thread)
    assert state.values["history_summary"] == "They asked about the first thing."
    assert _said(state.values["messages"]) == ["And the second thing?", _ANSWERS[1]]
    assert state.next == (), "nothing may be left pending: a thread with a next node reads as mid-run"
    assert turn_already_completed(last_turn_messages(state.values["messages"])), "the marker must not be the thread's last message"
    markers = [i for i, m in enumerate(state.values["messages"]) if isinstance(m, SystemMessage) and m.additional_kwargs.get(COMPACTION_MARKER_KEY)]
    questions = [i for i, m in enumerate(state.values["messages"]) if isinstance(m, HumanMessage)]
    assert len(markers) == 1 and markers[0] < questions[0], "the marker sits where the summarized turns were"
    assert _count(metrics.agent_compact_requests_total, outcome="compacted") == before + 1


async def test_the_summary_call_is_metered_to_the_caller_and_the_conversation(monkeypatch):
    _, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], "A summary.")
    await _say(thread, "first", "second")
    recorded: list = []

    async def record_call(ctx, **fields):
        recorded.append((ctx, fields["thread_id"], fields["kind"]))

    monkeypatch.setattr(usage_events, "record_call", record_call)

    await _compact(thread)

    assert recorded == [(TEST_CTX, thread, "compaction")]


async def test_the_conversation_goes_on_after_it_and_a_second_compaction_extends_the_summary(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], "Summary one.", _ANSWERS[2], "Summary one and two.")
    await _say(thread, "first", "second")
    await _compact(thread)
    await _say(thread, "third")

    events = await _compact(thread)

    assert events[0]["type"] == "compacted"
    state = await _state(graph, thread)
    assert state.values["history_summary"] == "Summary one and two."
    assert _said(state.values["messages"]) == ["third", _ANSWERS[2]]


async def test_one_exchange_is_nothing_to_compact_and_spends_no_model_call(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, _ANSWERS[0])  # a second call would exhaust the script and fail
    await _say(thread, "only question")

    events = await _compact(thread)

    assert [e["type"] for e in events] == ["system_note", "done"]
    assert events[0]["content"] == compact_module.NOTHING_TO_COMPACT


@pytest.mark.parametrize("summary", ["", "x" * (MAX_HISTORY_SUMMARY_CHARS + 1)], ids=["empty", "oversized"])
async def test_a_summary_that_cannot_be_used_changes_nothing(monkeypatch, summary):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], summary)
    await _say(thread, "first", "second")
    before = (await _state(graph, thread)).values["messages"]

    events = await _compact(thread)

    assert [(e["type"], e["code"]) for e in events] == [("error", "internal")]
    state = await _state(graph, thread)
    assert state.values["messages"] == before, "automatic compaction trims on a bad summary; a requested one must not"
    assert not state.values.get("history_summary")


async def test_a_failed_model_call_changes_nothing_and_never_leaks_its_text(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2])  # the script is spent: the summary call raises
    await _say(thread, "first", "second")
    before = (await _state(graph, thread)).values["messages"]

    events = await _compact(thread)

    assert [e["type"] for e in events] == ["error"] and "nothing was changed" in events[0]["content"]
    assert set(events[0]["details"]) <= {"error_class", "kind"}
    assert (await _state(graph, thread)).values["messages"] == before


async def test_a_stop_pressed_while_it_summarizes_means_it_is_not_applied(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], "A summary.")
    await _say(thread, "first", "second")
    before = (await _state(graph, thread)).values["messages"]

    async def stopped():
        return True

    events = await _compact(thread, cancel_check=stopped)

    assert [e["code"] for e in events] == ["cancelled"]
    assert (await _state(graph, thread)).values["messages"] == before


async def test_a_conversation_waiting_for_an_approval_is_left_waiting(monkeypatch):
    call = {"name": "add_note", "args": {"title": "t", "text": "n"}, "id": "call-1"}
    graph = build_graph(GraphDeps(llm=queue_llm(AIMessage(content=_ANSWERS[0]), AIMessage(content="", tool_calls=[call]))), checkpointer=MemorySaver())

    async def fake_init_graph_async():
        return graph

    monkeypatch.setattr(agent_module, "init_graph_async", fake_init_graph_async)
    thread = str(uuid.uuid4())
    await _say(thread, "first")
    paused = [e async for e in stream_module.astream_events_turn("note this", thread, TEST_CTX)]
    assert paused[-1]["type"] == "approval_required"

    events = await _compact(thread)

    assert [e["code"] for e in events] == ["pending_approval"]
    assert (await _state(graph, thread)).next == ("human_approval",)


async def test_a_spend_limit_refuses_before_any_model_call(monkeypatch):
    graph, thread = _graph_and_thread(monkeypatch, *_ANSWERS[:2], "must not be asked for")
    await _say(thread, "first", "second")

    async def over_budget(ctx):
        return ErrorEnvelope(ErrorCode.TENANT_BUDGET_EXCEEDED, "Over budget.")

    monkeypatch.setattr(agent_module, "allowance_refusal", over_budget)

    events = await _compact(thread)

    assert [e["code"] for e in events] == ["tenant_budget_exceeded"]
    assert not (await _state(graph, thread)).values.get("history_summary")


async def test_a_missing_ctx_is_refused(monkeypatch):
    _, thread = _graph_and_thread(monkeypatch)

    events = [e async for e in compact_module.astream_events_compact(thread, None)]  # type: ignore[arg-type]  # the point of the test

    assert [e["type"] for e in events] == ["error"]
