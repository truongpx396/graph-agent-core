"""`GET /chat/events`: a page is told when a turn starts or ends in a conversation it may read, so it stops asking (specs/035; routers/hints.py).

The handler is called as a plain function and its body iterated (the repo's way, and the only way to read an endless stream: httpx's ASGI transport waits for a response to
end). What is held here is what a stream must never get wrong: who hears what, what bounds it, and that nothing it acquires outlives it.
"""
import asyncio
import json
import signal
import threading

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter

from app.adapters.inbound.api import drain as drain_module
from app.adapters.inbound.api.events import HintStreamEvent
from app.adapters.inbound.api.routers import hints as route
from app.agent.runtime import hints as publisher
from app.agent.runtime import sessions
from app.agent.runtime.core import bind_domain
from app.core import hint_audience, metrics
from app.core.session_access import AccessRules
from app.ports.outbound.hints import Hint
from app.ports.outbound.sessions import session_store
from tests.conftest import metric_value as count
from tests.fakes.sessions import InMemorySessionStore

TEAM = AccessRules(flagged_domains=frozenset({"ops"}), reader_roles=frozenset({"reader"}))
ALICE = {"tenant": "acme", "principal": "alice", "claims": {}}
BOB = {"tenant": "acme", "principal": "bob", "claims": {"roles": ["reader"]}}  # a teammate: a reader in the team's domain
STRANGER = {"tenant": "acme", "principal": "eve", "claims": {}}
EVENT = TypeAdapter(HintStreamEvent)


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setattr(route, "HINTS_ENABLED", True)
    monkeypatch.setattr(publisher, "HINTS_ENABLED", True)
    monkeypatch.setattr(sessions, "access_rules", lambda: TEAM)
    monkeypatch.setattr(drain_module, "drain", drain_module.Drain())  # one per test: an event that was set stays set
    route._open.clear()
    yield
    route._open.clear()


@pytest.fixture
def rows():
    store = InMemorySessionStore()
    with session_store.overriding(store):
        yield store


async def frames(response, *, validate=True):
    """The `data:` frames of an open response as parsed events; a comment comes back as the string `keepalive`."""
    async for chunk in response.body_iterator:
        if chunk.startswith(":"):
            yield "keepalive"
        else:
            body = json.loads(chunk.removeprefix("data: ").strip())
            if validate:
                EVENT.validate_python(body)  # the committed document says what a frame is: a frame outside it fails here
            yield body


async def next_frame(stream, timeout=2):
    return await asyncio.wait_for(anext(stream), timeout)


async def test_a_stream_says_hello_once_it_is_listening_and_then_forwards_hints(hint_bus):
    response = await route.chat_events(ALICE)
    stream = frames(response)

    hello = await next_frame(stream)
    assert hello == {"type": "hello", "max_age_seconds": route.HINTS_MAX_AGE_SECONDS, "keepalive_seconds": route.HINTS_KEEPALIVE_SECONDS}
    assert len(hint_bus.subscriptions) == 1  # listening before it said so: nothing published after `hello` is missed

    await hint_bus.publish([hint_audience.person_channel("acme", "alice")], Hint("started", "t-1", "ecorp"))
    assert await next_frame(stream) == {"type": "hint", "kind": "started", "thread_id": "t-1", "domain": "ecorp"}
    await stream.aclose()


async def test_a_silent_stream_sends_a_comment_so_a_proxy_does_not_close_it(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_KEEPALIVE_SECONDS", 0.05)  # a fraction of a second only to keep the test short: the contract says whole seconds
    stream = frames(await route.chat_events(ALICE), validate=False)

    await next_frame(stream)  # hello

    assert await next_frame(stream) == "keepalive"
    await stream.aclose()


async def test_a_resync_reaches_the_page_as_a_hint_it_can_act_on(hint_bus):
    stream = frames(await route.chat_events(ALICE))
    await next_frame(stream)

    await hint_bus.publish([hint_audience.person_channel("acme", "alice")], Hint("resync"))

    assert await next_frame(stream) == {"type": "hint", "kind": "resync", "thread_id": "", "domain": ""}
    await stream.aclose()


# ---- who hears what: the stream and the publisher, end to end ---------------------------------------------------------------------


async def test_a_teammate_hears_a_team_run_and_a_stranger_does_not(rows, hint_bus):
    rows.add("sysrun:1", tenant="acme", principal="service", domain="ops", shared=True)
    teammate, stranger = frames(await route.chat_events(BOB)), frames(await route.chat_events(STRANGER))
    await next_frame(teammate)
    await next_frame(stranger)

    with bind_domain("ops"):
        await publisher.announce({"tenant": "acme", "principal": "service", "claims": {}}, "sysrun:1", "started")

    assert await next_frame(teammate) == {"type": "hint", "kind": "started", "thread_id": "sysrun:1", "domain": "ops"}
    with pytest.raises(TimeoutError):
        await next_frame(stranger, timeout=0.1)
    await teammate.aclose()
    await stranger.aclose()


async def test_a_persons_own_conversation_is_heard_by_them_and_not_by_a_teammate_even_in_a_team_domain(rows, hint_bus):
    rows.add("mine", tenant="acme", principal="alice", domain="ops", shared=False)
    owner, teammate = frames(await route.chat_events(ALICE)), frames(await route.chat_events(BOB))
    await next_frame(owner)
    await next_frame(teammate)

    with bind_domain("ops"):
        await publisher.announce(ALICE, "mine", "settled")

    assert (await next_frame(owner))["thread_id"] == "mine"
    with pytest.raises(TimeoutError):
        await next_frame(teammate, timeout=0.1)
    await owner.aclose()
    await teammate.aclose()


async def test_a_person_in_another_tenant_never_hears_it_whatever_their_roles(rows, hint_bus):
    rows.add("sysrun:1", tenant="acme", principal="service", domain="ops", shared=True)
    other = frames(await route.chat_events({"tenant": "other-co", "principal": "bob", "claims": {"roles": ["reader"]}}))
    await next_frame(other)

    with bind_domain("ops"):
        await publisher.announce({"tenant": "acme", "principal": "service", "claims": {}}, "sysrun:1", "started")

    with pytest.raises(TimeoutError):
        await next_frame(other, timeout=0.1)
    await other.aclose()


async def test_a_reader_listens_on_the_team_channel_and_a_stranger_only_on_their_own(hint_bus):
    bob_stream, stranger_stream = frames(await route.chat_events(BOB)), frames(await route.chat_events(STRANGER))
    await next_frame(bob_stream)
    await next_frame(stranger_stream)

    assert set(hint_bus.subscribed[-2]) == {hint_audience.person_channel("acme", "bob"), hint_audience.domain_channel("acme", "ops")}
    assert hint_bus.subscribed[-1] == (hint_audience.person_channel("acme", "eve"),)
    await bob_stream.aclose()
    await stranger_stream.aclose()


# ---- what bounds it ------------------------------------------------------------------------------------------------------------------


async def test_the_server_ends_a_stream_at_its_age_and_says_why(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_MAX_AGE_SECONDS", 0.1)
    before = count(metrics.agent_hint_streams_closed_total, reason="age")
    response = await route.chat_events(ALICE)

    seen = [frame async for frame in frames(response, validate=False) if frame != "keepalive"]  # a fractional age only keeps the test short
    await response({"type": "http"}, _never_disconnects, _discard)  # the response's own lifecycle is what gives the seat back

    assert [frame["type"] for frame in seen] == ["hello", "bye"] and seen[-1]["reason"] == "age"
    assert hint_bus.subscriptions == [] and route._open == {}
    assert count(metrics.agent_hint_streams_closed_total, reason="age") == before + 1


async def test_a_stop_signal_ends_every_stream_at_once_even_with_a_long_keepalive(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_KEEPALIVE_SECONDS", 30)
    one, two = frames(await route.chat_events(ALICE)), frames(await route.chat_events(BOB))
    await next_frame(one)
    await next_frame(two)

    drain_module.drain.begin()

    assert await next_frame(one, timeout=1) == {"type": "bye", "reason": "drain"}
    assert await next_frame(two, timeout=1) == {"type": "bye", "reason": "drain"}
    for stream in (one, two):
        with pytest.raises(StopAsyncIteration):
            await next_frame(stream)  # and the stream ends after it, as the server then finishes the response
    assert hint_bus.subscriptions == []


async def test_a_stream_asked_for_while_the_api_is_stopping_is_refused_with_a_wait(hint_bus):
    drain_module.drain.begin()

    with pytest.raises(HTTPException) as refused:
        await route.chat_events(ALICE)

    assert refused.value.status_code == 503 and refused.value.headers == {"Retry-After": "5"} and route._open == {}


async def test_a_person_holds_at_most_the_allowed_number_and_a_closed_stream_makes_room(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_MAX_PER_PERSON", 2)
    first = await route.chat_events(ALICE)
    await route.chat_events(ALICE)
    refused_before = count(metrics.agent_hint_stream_refused_total, reason="too_many")

    with pytest.raises(HTTPException) as refused:
        await route.chat_events(ALICE)
    assert refused.value.status_code == 429 and refused.value.headers == {"Retry-After": "30"}
    assert count(metrics.agent_hint_stream_refused_total, reason="too_many") == refused_before + 1
    await route.chat_events(BOB)  # another person is not counted against them
    await route.chat_events({"tenant": "other-co", "principal": "alice", "claims": {}})  # nor the same name in another tenant

    first._seat.release()
    await route.chat_events(ALICE)  # room again


async def test_a_burst_of_connects_cannot_all_pass_the_check(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_MAX_PER_PERSON", 3)

    results = await asyncio.gather(*(route.chat_events(ALICE) for _ in range(20)), return_exceptions=True)

    assert sum(isinstance(r, HTTPException) for r in results) == 17 and route._open == {("acme", "alice"): 3}


async def test_while_hints_are_off_the_route_is_a_404_so_a_client_polls(monkeypatch, hint_bus):
    monkeypatch.setattr(route, "HINTS_ENABLED", False)
    before = count(metrics.agent_hint_stream_refused_total, reason="disabled")

    with pytest.raises(HTTPException) as refused:
        await route.chat_events(ALICE)

    assert refused.value.status_code == 404 and route._open == {}
    assert count(metrics.agent_hint_stream_refused_total, reason="disabled") == before + 1


# ---- nothing it acquires outlives it -------------------------------------------------------------------------------------------------


async def _never_disconnects():
    await asyncio.sleep(3600)


async def _discard(message):
    return None


async def test_a_page_that_disconnects_gives_back_its_seat_and_its_subscription(hint_bus):
    before = count(metrics.agent_hint_streams_closed_total, reason="client")
    response = await route.chat_events(ALICE)
    sent = []

    async def send(message):
        sent.append(message)

    async def disconnect():
        await asyncio.sleep(0.1)  # after the stream has said hello
        return {"type": "http.disconnect"}

    await asyncio.wait_for(response({"type": "http"}, disconnect, send), timeout=3)

    assert any(message.get("type") == "http.response.start" for message in sent)
    assert hint_bus.subscriptions == [] and route._open == {}
    assert count(metrics.agent_hint_streams_closed_total, reason="client") == before + 1


async def test_a_response_that_is_never_iterated_still_gives_back_its_seat(hint_bus):
    response = await route.chat_events(ALICE)

    async def disconnect():
        return {"type": "http.disconnect"}  # gone before a byte is sent

    await asyncio.wait_for(response({"type": "http"}, disconnect, _discard), timeout=3)

    assert route._open == {}


async def test_a_broker_that_cannot_be_reached_ends_the_stream_politely_and_gives_back_the_seat(hint_bus):
    class Down:
        def subscribe(self, channels):
            raise ConnectionError("redis is down")

    from app.ports.outbound.hints import hint_bus as slot

    before = count(metrics.agent_hint_streams_closed_total, reason="error")
    with slot.overriding(Down()):  # type: ignore[arg-type]  # a bus whose broker is down
        response = await route.chat_events(ALICE)
        seen = [frame async for frame in frames(response)]
        await response({"type": "http"}, _never_disconnects, _discard)

    assert seen == [{"type": "bye", "reason": "unavailable"}]
    assert route._open == {} and count(metrics.agent_hint_streams_closed_total, reason="error") == before + 1


# ---- the stop signal ----------------------------------------------------------------------------------------------------------------


@pytest.mark.skipif(threading.current_thread() is not threading.main_thread(), reason="a signal handler can only be installed from the main thread")
async def test_the_stop_signal_tells_the_streams_and_then_does_what_it_always_did():
    seen = []
    originals = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    try:
        for number in originals:
            signal.signal(number, lambda n, frame: seen.append(n))  # stands in for uvicorn's own handler
        draining = drain_module.Drain()
        draining.install(asyncio.get_running_loop())

        signal.raise_signal(signal.SIGTERM)
        await asyncio.wait_for(draining.wait(), timeout=2)

        assert draining.draining and seen == [signal.SIGTERM]
    finally:
        for number, handler in originals.items():
            signal.signal(number, handler)
