"""The may-be-waiting mark a run leaves on its conversation, which `GET /chat/approvals` reads by (RUNTIME_PATTERNS.md 123), and the stop it records beside it
when a turn ends before it finishes (163).

The one thing that matters: after any ending the mark is never FALSE while the conversation is paused."""
from contextlib import aclosing

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agent.graph.build import GraphDeps
from app.agent.runtime import hints
from app.agent.runtime import stream as stream_module
from app.agent.runtime.core import current_domain
from app.core import metrics
from app.ports.outbound.domains import AgentManifest
from app.ports.outbound.hints import Hint
from app.ports.outbound.sessions import session_store
from tests.agent.fakes import Domain, queue_llm
from tests.conftest import TEST_CTX, metric_value
from tests.ecorp import build_graph
from tests.fakes.sessions import InMemorySessionStore

THREAD = "mark-1"
ANSWER = "Here is the answer you asked me for just now."
WRITE = AIMessage(content="", tool_calls=[{"name": "save_note", "args": {"text": "x"}, "id": "c1"}])


class _Store(InMemorySessionStore):
    """Remembers every mark written; `fail` is how many writes fail first."""

    def __init__(self):
        super().__init__()
        self.marks: list[bool] = []
        self.stops: list[str | None] = []
        self.fail = 0

    async def set_approval_waiting(self, tenant, principal, thread_id, domain, *, waiting, only_unchecked=False):
        if self.fail:
            self.fail -= 1
            raise ConnectionError("appdata is unreachable")
        self.marks.append(waiting)
        await super().set_approval_waiting(tenant, principal, thread_id, domain, waiting=waiting, only_unchecked=only_unchecked)

    async def set_turn_end(self, tenant, principal, thread_id, domain, *, waiting, stopped):
        if self.fail:
            self.fail -= 1
            raise ConnectionError("appdata is unreachable")
        self.marks.append(waiting)
        self.stops.append(stopped)
        await super().set_turn_end(tenant, principal, thread_id, domain, waiting=waiting, stopped=stopped)


@pytest.fixture
def store():
    sessions = _Store()
    with session_store.overriding(sessions):
        yield sessions


def _graph(monkeypatch, *answers):
    @tool
    async def save_note(text: str) -> str:
        """Save a note."""
        return "saved"

    manifest = AgentManifest(name="notes", system_prompt="You keep notes.", prefetch="never", suggest_followups=False)
    graph = build_graph(GraphDeps(llm=queue_llm(*answers), cache_get=_never), manifest=manifest, domain=Domain([save_note], {"save_note": "mutating"}))

    async def this_graph(*args, **kwargs):
        return graph

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)
    return graph


async def _never(*args, **kwargs):
    return None


def _turn():
    return stream_module.astream_events_turn("note x", THREAD, TEST_CTX)


async def _types(events):
    return [e["type"] async for e in events]


def _mark(store):
    return store.rows[THREAD]["approval_waiting"]


def _stopped(store):
    return store.rows[THREAD]["stopped"]


async def test_a_run_that_pauses_leaves_the_conversation_marked_and_a_finished_one_clears_it(store, monkeypatch):
    _graph(monkeypatch, WRITE, AIMessage(content=ANSWER))

    assert (await _types(_turn()))[-1] == "approval_required"
    assert _mark(store) is True and store.marks == [True, True], "marked before the graph runs, and again at the pause"

    assert (await _types(stream_module.astream_events_resume(THREAD, approved=True, ctx=TEST_CTX)))[-1] == "done"
    assert _mark(store) is False


async def test_a_pause_is_marked_even_if_the_mark_at_the_start_was_lost(store, monkeypatch):
    _graph(monkeypatch, WRITE)
    store.fail = 1
    before = metric_value(metrics.agent_approval_mark_failed_total)

    assert (await _types(_turn()))[-1] == "approval_required"

    assert _mark(store) is True
    assert metric_value(metrics.agent_approval_mark_failed_total) == before + 1


async def test_a_mark_that_cannot_be_written_does_not_fail_the_turn(store, monkeypatch):
    _graph(monkeypatch, AIMessage(content=ANSWER))
    store.fail = 99

    assert (await _types(_turn()))[-1] == "done"


async def test_a_cancelled_pause_clears_the_mark(store, monkeypatch):
    _graph(monkeypatch, WRITE)
    await _types(_turn())

    assert await stream_module.cancel_run(THREAD, TEST_CTX) is True

    assert _mark(store) is False


async def test_a_cancelled_pause_tells_the_pages_that_may_read_it(store, monkeypatch, hint_bus):
    """The stop button and the expiry sweep end a pause without a worker job, so the worker's `settled` never comes (specs/035): an approvals list left to its poll."""
    monkeypatch.setattr(hints, "HINTS_ENABLED", True)
    _graph(monkeypatch, WRITE)
    await _types(_turn())

    assert await stream_module.cancel_run(THREAD, TEST_CTX) is True

    assert [hint for _channels, hint in hint_bus.published] == [Hint("settled", THREAD, current_domain())]


async def test_a_cancel_with_nothing_paused_tells_nobody(store, monkeypatch, hint_bus):
    monkeypatch.setattr(hints, "HINTS_ENABLED", True)
    _graph(monkeypatch, AIMessage(content=ANSWER))
    await _types(_turn())

    assert await stream_module.cancel_run(THREAD, TEST_CTX) is False

    assert hint_bus.published == []


async def test_a_run_that_fails_without_pausing_clears_the_mark(store, monkeypatch):
    _graph(monkeypatch)  # no answer queued: the model call fails

    assert (await _types(_turn()))[-1] == "error"

    assert _mark(store) is False


async def test_a_run_nobody_saw_end_stays_marked(store, monkeypatch):
    """A worker that dies or is stopped mid-turn: the graph may have paused, and nothing settles the mark."""
    _graph(monkeypatch, AIMessage(content=ANSWER))

    async with aclosing(_turn()) as events:
        async for _event in events:
            break

    assert _mark(store) is True


async def test_after_an_error_a_checkpoint_that_cannot_be_read_leaves_the_mark(store):
    store.add(THREAD, tenant=TEST_CTX["tenant"], principal=TEST_CTX["principal"])
    store.rows[THREAD]["approval_waiting"] = True

    class _Unreadable:
        async def aget_state(self, cfg):
            raise ConnectionError("the checkpointer is unreachable")

    await stream_module._settle_turn_end(_Unreadable(), {"configurable": {"thread_id": THREAD}}, TEST_CTX, THREAD, {"type": "error", "code": "timeout"})

    assert _mark(store) is True and store.marks == [] and _stopped(store) is None, "unknown is not stopped: the run may be paused"


async def test_a_run_that_fails_without_pausing_records_that_it_stopped_and_the_next_turn_clears_it(store, monkeypatch):
    """A team run nobody watches: its error event went to a stream nobody read, and the conversation looked empty (specs/034, Part 5)."""
    _graph(monkeypatch)  # no answer queued: the model call fails

    assert (await _types(_turn()))[-1] == "error"
    assert _stopped(store) == "error"

    _graph(monkeypatch, AIMessage(content=ANSWER))
    events = _turn()
    async with aclosing(events):
        await events.__anext__()  # the turn has started: what the last one left is cleared before the graph runs
        assert _stopped(store) is None
    assert store.stops[-1] is None


async def test_a_timeout_is_recorded_as_a_timeout_and_a_pause_never_as_a_stop(store):
    store.add(THREAD, tenant=TEST_CTX["tenant"], principal=TEST_CTX["principal"])

    class _NotPaused:
        next, tasks = (), ()

        async def aget_state(self, cfg):
            return self

    cfg = {"configurable": {"thread_id": THREAD}}
    await stream_module._settle_turn_end(_NotPaused(), cfg, TEST_CTX, THREAD, {"type": "error", "code": "timeout"})
    assert (_mark(store), _stopped(store)) == (False, "timeout")

    await stream_module._settle_turn_end(_NotPaused(), cfg, TEST_CTX, THREAD, {"type": "done"})
    assert _stopped(store) is None, "an answer clears it"


async def test_a_run_that_paused_before_its_error_is_waiting_not_stopped(store, monkeypatch):
    """A timeout that lands after the pause was checkpointed: the run waits for an approver, so the row must not tell the team it stopped."""
    _graph(monkeypatch, WRITE)
    assert (await _types(_turn()))[-1] == "approval_required"
    graph = await stream_module.runtime_module.init_graph_async()

    await stream_module._settle_turn_end(graph, {"configurable": {"thread_id": THREAD}}, TEST_CTX, THREAD, {"type": "error", "code": "timeout"})

    assert (_mark(store), _stopped(store)) == (True, None)


@pytest.mark.parametrize(("code", "stopped"), [("timeout", "timeout"), ("cancelled", "cancelled"), ("internal", "error"), (None, "error")])
def test_the_stop_says_only_the_person_facing_kind(code, stopped):
    assert stream_module.stop_reason({"type": "error", "code": code, "message": "secret detail"}) == stopped
