"""A worker tells a channel that a conversation waits for its person (specs/030; app/adapters/inbound/workers/agent_worker.py::_publish_events).

Only when the event the person's own client is waiting for was already published, only for a turn somebody can answer, and never as a way to fail the turn.
"""
import pytest

from app.adapters.inbound.workers import agent_worker
from app.core import metrics
from app.ports.outbound.approval_hints import approval_hints
from tests.adapters.inbound.workers.test_agent_worker import (
    _entry,
    _process,
    _published,
)
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.conftest import metric_value as _count

PAUSE = {"type": "approval_required", "tool_calls": [], "approval_id": "ap-1", "items": []}
CTX = {"tenant": "acme", "principal": "p-ann", "claims": {}}


@pytest.fixture
def paused_turn(monkeypatch):
    async def turn(text, thread_id, ctx, **kwargs):
        yield PAUSE

    async def unattended(text, thread_id, ctx, **kwargs):
        yield {"type": "done"}

    async def resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
        yield PAUSE

    async def continued(thread_id, ctx, cancel_check=None):
        yield PAUSE

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    monkeypatch.setattr(agent_worker, "astream_events_turn_unattended", unattended)
    monkeypatch.setattr(agent_worker, "astream_events_resume", resume)
    monkeypatch.setattr(agent_worker, "astream_events_continue_turn", continued)


async def test_a_turn_that_ends_at_an_approval_is_announced_for_its_person_and_domain(paused_turn):
    client = FakeRedis()
    entry_id, fields = _entry(request_id="r1", thread_id="t-1", ctx=CTX)

    await _process(client, entry_id, fields)

    assert _published(client, "r1") == [PAUSE]
    assert approval_hints.get().announced == [("acme", "p-ann", "t-1", "ecorp")]


async def test_a_resume_that_reaches_another_approval_is_announced_too(paused_turn):
    client = FakeRedis()
    entry_id, fields = _entry(kind="resume", request_id="r2", thread_id="t-2", ctx=CTX)

    await _process(client, entry_id, fields)

    assert approval_hints.get().announced == [("acme", "p-ann", "t-2", "ecorp")]


async def test_a_turn_that_finishes_announces_nothing(monkeypatch):
    async def turn(text, thread_id, ctx, **kwargs):
        yield {"type": "token", "content": "hi"}
        yield {"type": "done"}

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    entry_id, fields = _entry(request_id="r3", ctx=CTX)

    await _process(FakeRedis(), entry_id, fields)

    assert approval_hints.get().announced == []


async def test_an_unattended_turn_announces_nothing_because_its_pause_is_declined_before_anyone_could_answer(paused_turn):
    """The Telegram channel's turns: a hint for them would name a pause that no longer exists."""
    entry_id, fields = _entry(request_id="r4", ctx=CTX, unattended=True)

    await _process(FakeRedis(), entry_id, fields)

    assert approval_hints.get().announced == []


async def test_the_hint_is_sent_after_the_event_the_persons_own_client_is_waiting_for(paused_turn):
    order = []
    client = FakeRedis()
    real_publish = agent_worker.publish_result

    async def publish(client, stream_id, event):
        order.append(("event", event["type"]))
        await real_publish(client, stream_id, event)

    class Recorder:
        async def announce(self, tenant, principal, thread_id, domain):
            order.append(("hint", thread_id))

    entry_id, fields = _entry(request_id="r5", thread_id="t-5", ctx=CTX)
    with approval_hints.overriding(Recorder()):
        agent_worker_publish = agent_worker.publish_result
        agent_worker.publish_result = publish
        try:
            await _process(client, entry_id, fields)
        finally:
            agent_worker.publish_result = agent_worker_publish

    assert [item for item in order if item[0] == "hint" or item == ("event", "approval_required")] == [("event", "approval_required"), ("hint", "t-5")]


async def test_a_hint_that_cannot_be_sent_is_counted_and_the_turn_still_ends_at_its_pause(paused_turn):
    approval_hints.get().fail = ConnectionError("redis down")
    client = FakeRedis()
    entry_id, fields = _entry(request_id="r6", ctx=CTX)
    failed = _count(metrics.agent_approval_hint_total, outcome="failed")

    await _process(client, entry_id, fields)

    assert _published(client, "r6") == [PAUSE], "the person's own client was told, hint or no hint"
    assert _count(metrics.agent_approval_hint_total, outcome="failed") == failed + 1


async def test_a_turn_that_ends_on_an_error_is_handed_to_the_stop_notice_after_its_event(monkeypatch):
    """A team run nobody watches (RUNTIME_PATTERNS.md 163): the worker is the one place that sees its last event. Which conversations are told is the runtime's."""
    error = {"type": "error", "content": "The request took too long.", "code": "timeout", "message": "The request took too long."}

    async def turn(text, thread_id, ctx, **kwargs):
        yield error

    told = []

    async def announce_stopped(ctx, thread_id, reason):
        told.append((ctx["tenant"], thread_id, reason, _published(client, "r7")))

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    monkeypatch.setattr(agent_worker.approval_hints, "announce_stopped", announce_stopped)
    client = FakeRedis()
    entry_id, fields = _entry(request_id="r7", thread_id="t-7", ctx=CTX)

    await _process(client, entry_id, fields)

    assert told == [("acme", "t-7", "timeout", [error])], "after the event is published, with the person-facing kind"
    assert approval_hints.get().announced == []


async def test_an_unattended_turns_error_is_not_a_stop_notice(monkeypatch):
    async def unattended(text, thread_id, ctx, **kwargs):
        yield {"type": "error", "content": "x", "code": "internal", "message": "x"}

    async def must_not(*a, **k):
        raise AssertionError("an unattended turn is passed no `announce_to`")

    monkeypatch.setattr(agent_worker, "astream_events_turn_unattended", unattended)
    monkeypatch.setattr(agent_worker.approval_hints, "announce_stopped", must_not)
    entry_id, fields = _entry(request_id="r8", ctx=CTX, unattended=True)

    await _process(FakeRedis(), entry_id, fields)
