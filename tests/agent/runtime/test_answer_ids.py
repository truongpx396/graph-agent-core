"""An answer has an id a rating can name, and carries the Langfuse trace it was written in (RUNTIME_PATTERNS.md 129). Real turns through the real graph."""
import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_openai.chat_models.base import _convert_message_to_dict

from app.agent.graph.build import GraphDeps
from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.agent.runtime import core as runtime_module
from app.agent.runtime import stream as stream_module
from tests.agent.fakes import queue_llm
from tests.agent.runtime.test_streaming_terminal_events import TEST_CTX
from tests.ecorp import build_graph

GOOD = "Refunds are possible within thirty days of purchase, with a receipt."


class _Trace:
    def __init__(self, ident):
        self.id = ident

    def update(self, **fields):
        pass

    def score(self, **fields):
        pass


@pytest.fixture
def traces(monkeypatch):
    """Each run opens its own trace, numbered in order."""
    opened: list[_Trace] = []

    def open_trace(*args):
        opened.append(_Trace(f"trace-{len(opened) + 1}"))
        return opened[-1], []

    monkeypatch.setattr(stream_module, "_open_trace", open_trace)
    return opened


def _install(monkeypatch, graph):
    async def init_graph_async():
        return graph

    monkeypatch.setattr(runtime_module, "init_graph_async", init_graph_async)


async def _turn(thread, text="what is the refund policy?", **kwargs):
    return [e async for e in stream_module.astream_events_turn(text, thread, TEST_CTX, **kwargs)]


async def _stored(graph, thread):
    return (await graph.aget_state({"configurable": {"thread_id": thread}})).values["messages"]


async def test_done_names_the_answer_the_transcript_names_and_the_answer_carries_its_trace(monkeypatch, traces):
    graph = build_graph(GraphDeps(llm=queue_llm(AIMessage(content=GOOD))))
    _install(monkeypatch, graph)
    thread = str(uuid.uuid4())

    events = await _turn(thread)

    replay = await stream_module.get_session_messages(thread)
    assert events[-1] == {"type": "done", "message_id": replay[-1]["message_id"]}
    assert "message_id" not in replay[0], "a person's own message is not rated"
    assert (await _stored(graph, thread))[-1].additional_kwargs[ANSWER_TRACE_KEY] == "trace-1"


async def test_an_answer_the_model_did_not_write_carries_its_trace_too(monkeypatch, traces):
    async def cache_get(ctx, query, scope=None):
        return "A cached answer, not freshly generated.", []

    graph = build_graph(GraphDeps(llm=queue_llm(), cache_get=cache_get))
    _install(monkeypatch, graph)
    thread = str(uuid.uuid4())

    events = await _turn(thread)

    answer = (await _stored(graph, thread))[-1]
    assert events[-1]["message_id"] == answer.id and answer.additional_kwargs[ANSWER_TRACE_KEY] == "trace-1"


async def test_an_answer_after_an_approval_carries_the_trace_that_wrote_it_not_the_one_that_asked(monkeypatch, traces):
    call = AIMessage(content="", tool_calls=[{"name": "calculator", "args": {"expression": "2+2"}, "id": "c1"}])
    graph = build_graph(GraphDeps(llm=queue_llm(call, AIMessage(content="The calculation gives four in total."))))
    _install(monkeypatch, graph)
    thread = str(uuid.uuid4())

    paused = await _turn(thread, "what is 2+2?", require_approval=True)
    resumed = [e async for e in stream_module.astream_events_resume(thread, approved=True, ctx=TEST_CTX)]

    assert paused[-1]["type"] == "approval_required"
    stored = await _stored(graph, thread)
    assert resumed[-1] == {"type": "done", "message_id": stored[-1].id}
    assert stored[-1].additional_kwargs[ANSWER_TRACE_KEY] == "trace-2"
    replay = await stream_module.get_session_messages(thread)
    assert [m.get("message_id") for m in replay if m["role"] == "assistant"] == [stored[-1].id], "only the answer: the call that asked has no text"


async def test_without_tracing_nothing_is_noted_and_the_answer_can_still_be_rated(monkeypatch):
    monkeypatch.setattr(stream_module, "_open_trace", lambda *a: (None, []))
    graph = build_graph(GraphDeps(llm=queue_llm(AIMessage(content=GOOD))))
    _install(monkeypatch, graph)
    thread = str(uuid.uuid4())

    events = await _turn(thread)

    answer = (await _stored(graph, thread))[-1]
    assert events[-1]["message_id"] == answer.id and ANSWER_TRACE_KEY not in answer.additional_kwargs


def test_the_model_is_never_sent_the_noted_trace():
    """It rides on the message through later turns; pinned against the installed client, which forwards a fixed set of `additional_kwargs`."""
    sent = _convert_message_to_dict(AIMessage(content=GOOD, additional_kwargs={ANSWER_TRACE_KEY: "trace-1"}))

    assert sent == {"role": "assistant", "content": GOOD}
