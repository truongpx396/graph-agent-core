"""A worker says a turn started and ended, in that order, after the events a page reads (specs/035; app/adapters/inbound/workers/agent_worker.py).

`started` comes right after the worker's "started" event is on the results stream, which is what `GET /chat/sessions/{id}/live` looks for: a page told earlier would ask,
be told "nothing yet" and wait for its safety poll. `settled` comes after the terminal event, the error event of a job that failed included.
"""
import json

import pytest

from app.adapters.inbound.workers import agent_worker
from app.agent.runtime import hints
from app.ports.outbound.jobs import results_stream_key
from app.ports.outbound.sessions import session_store
from tests.adapters.inbound.workers.test_agent_worker import _entry, _process
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.fakes.sessions import InMemorySessionStore

CTX = {"tenant": "acme", "principal": "p-ann", "claims": {}}


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(hints, "HINTS_ENABLED", True)
    store = InMemorySessionStore()
    store.add("t-1", tenant="acme", principal="p-ann", domain="ecorp")
    with session_store.overriding(store):
        yield


def _watch(client, request_id, hint_bus, monkeypatch):
    """Records the types of the events on the results stream at the moment each hint is published."""
    seen: list[tuple[str, list[str]]] = []
    real = hint_bus.publish

    async def spy(channels, hint):
        events = [json.loads(f["payload"]) for _, f in client.streams.get(results_stream_key(request_id), [])]
        seen.append((hint.kind, [e["type"] if e["type"] != "status" else f"status:{e['state']}" for e in events]))
        await real(channels, hint)

    monkeypatch.setattr(hint_bus, "publish", spy)
    return seen


async def test_a_turn_says_started_after_its_started_event_and_settled_after_its_last(monkeypatch, hint_bus):
    async def turn(text, thread_id, ctx, **kwargs):
        yield {"type": "token", "content": "hi"}
        yield {"type": "done"}

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    client = FakeRedis()
    seen = _watch(client, "r1", hint_bus, monkeypatch)
    entry_id, fields = _entry(request_id="r1", thread_id="t-1", ctx=CTX)

    await _process(client, entry_id, fields)

    assert seen == [("started", ["status:started"]), ("settled", ["status:started", "token", "done"])]
    assert [hint.kind for _, hint in hint_bus.published] == ["started", "settled"]


async def test_a_turn_that_ends_at_an_approval_settles_after_the_pause_event(monkeypatch, hint_bus):
    async def turn(text, thread_id, ctx, **kwargs):
        yield {"type": "approval_required", "tool_calls": [], "approval_id": "ap-1", "items": []}

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    client = FakeRedis()
    seen = _watch(client, "r2", hint_bus, monkeypatch)
    entry_id, fields = _entry(request_id="r2", thread_id="t-1", ctx=CTX)

    await _process(client, entry_id, fields)

    assert seen[-1] == ("settled", ["status:started", "approval_required"])


async def test_a_turn_that_fails_settles_after_the_error_event(monkeypatch, hint_bus):
    async def turn(text, thread_id, ctx, **kwargs):
        raise RuntimeError("boom")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    client = FakeRedis()
    seen = _watch(client, "r3", hint_bus, monkeypatch)
    entry_id, fields = _entry(request_id="r3", thread_id="t-1", ctx=CTX)

    await _process(client, entry_id, fields)

    assert seen[-1] == ("settled", ["status:started", "error"])


async def test_a_job_that_was_withdrawn_before_it_ran_says_nothing(monkeypatch, hint_bus):
    async def not_claimed(client, request_id):
        return False

    monkeypatch.setattr(agent_worker, "claim_job", not_claimed)
    entry_id, fields = _entry(request_id="r4", thread_id="t-1", ctx=CTX)

    await _process(FakeRedis(), entry_id, fields)

    assert hint_bus.published == []


async def test_a_hint_that_fails_never_fails_the_turn(monkeypatch, hint_bus):
    async def turn(text, thread_id, ctx, **kwargs):
        yield {"type": "token", "content": "hi"}
        yield {"type": "done"}

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    hint_bus.fail = ConnectionError("redis is down")
    client = FakeRedis()
    entry_id, fields = _entry(request_id="r5", thread_id="t-1", ctx=CTX)

    await _process(client, entry_id, fields)

    types = [json.loads(f["payload"])["type"] for _, f in client.streams[results_stream_key("r5")]]
    assert types == ["status", "token", "done"]  # no error event: the turn ended as it would without hints


async def test_nothing_is_published_while_hints_are_off(monkeypatch, hint_bus):
    async def turn(text, thread_id, ctx, **kwargs):
        yield {"type": "done"}

    monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
    monkeypatch.setattr(hints, "HINTS_ENABLED", False)
    entry_id, fields = _entry(request_id="r6", thread_id="t-1", ctx=CTX)

    await _process(FakeRedis(), entry_id, fields)

    assert hint_bus.published == []
