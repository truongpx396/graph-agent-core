"""The Redis hint bus: one Pub/Sub connection per process, a bounded queue per listening page (specs/035; app/adapters/outbound/redis/hints.py).

Hermetic: a small fake of what the bus asks of redis-py. `tests/integration/test_hint_bus_real_redis.py` runs the same promises against a real server, which is where
Pub/Sub's own behaviour (and redis-py's reconnect) is proved rather than assumed.
"""
import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from app.adapters.outbound.redis import hints as bus_module
from app.adapters.outbound.redis.hints import RedisHintBus
from app.core import metrics
from app.ports.outbound.hints import Hint
from tests.conftest import metric_value as count


class FakePubSub:
    def __init__(self, server: "FakeServer") -> None:
        self.server = server
        self.channels: set[str] = set()
        self.inbox: asyncio.Queue[dict[str, str]] = asyncio.Queue()
        self.subscribe_calls: list[tuple[str, ...]] = []
        self.unsubscribe_calls: list[tuple[str, ...]] = []
        self.closed = False
        self.fail_next: Exception | None = None
        self.subscribe_error: Exception | None = None

    async def subscribe(self, *channels: str) -> None:
        if self.subscribe_error is not None:
            raise self.subscribe_error
        self.subscribe_calls.append(channels)
        self.channels.update(channels)

    async def unsubscribe(self, *channels: str) -> None:
        self.unsubscribe_calls.append(channels)
        self.channels.difference_update(channels)

    async def get_message(self, ignore_subscribe_messages: bool = False, timeout: float = 0.0):
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        try:
            return await asyncio.wait_for(self.inbox.get(), timeout)
        except TimeoutError:
            return None

    async def aclose(self) -> None:
        self.closed = True


class FakeServer:
    """Stands in for the Redis server and the client the bus is given."""

    def __init__(self) -> None:
        self.pubsubs: list[FakePubSub] = []
        self.sent: list[tuple[str, str]] = []

    def pubsub(self) -> FakePubSub:
        pubsub = FakePubSub(self)
        self.pubsubs.append(pubsub)
        return pubsub

    @asynccontextmanager
    async def pipeline(self, transaction: bool = False):
        batch: list[tuple[str, str]] = []

        class Pipe:
            def publish(self, channel: str, payload: str) -> None:
                batch.append((channel, payload))

            async def execute(self) -> None:
                server.sent.extend(batch)
                for channel, payload in batch:
                    server.deliver(channel, payload)

        server = self
        yield Pipe()

    def deliver(self, channel: str, payload: object) -> None:
        for pubsub in self.pubsubs:
            if channel in pubsub.channels:
                pubsub.inbox.put_nowait({"type": "message", "channel": channel, "data": payload})


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(bus_module, "_READ_SECONDS", 0.02)
    monkeypatch.setattr(bus_module, "_RETRY_SECONDS", 0.01)


@pytest.fixture
def server():
    return FakeServer()


def make(server, size=64):
    return RedisHintBus(client=server, queue_size=size)  # type: ignore[arg-type]  # the fake has the few methods the bus calls


STARTED = Hint("started", "t-1", "ops")


async def test_a_hint_reaches_every_listener_on_its_channel_and_no_other(server):
    bus = make(server)
    async with bus.subscribe(["a"]) as one, bus.subscribe(["a", "b"]) as two, bus.subscribe(["c"]) as other:
        await bus.publish(["a"], STARTED)

        assert await one.next(1) == STARTED
        assert await two.next(1) == STARTED
        assert await other.next(0.05) is None


async def test_a_hint_published_to_two_channels_is_delivered_once_to_a_listener_on_both(server):
    bus = make(server)
    async with bus.subscribe(["a", "b"]) as both, bus.subscribe(["b"]) as one:
        await bus.publish(["a", "b"], STARTED)  # the owner of a team conversation who is also one of its approvers is on both channels

        assert await both.next(1) == STARTED
        assert await both.next(0.05) is None
        assert await one.next(1) == STARTED
        await bus.publish(["a", "b"], STARTED)  # a second publish of the same hint is a second hint, not a repeat
        assert await both.next(1) == STARTED


async def test_publishing_to_several_channels_is_one_pipeline(server):
    await make(server).publish(["a", "b"], STARTED)

    first, second = (json.loads(payload) for _, payload in server.sent)
    assert [channel for channel, _ in server.sent] == ["a", "b"]
    assert first["i"] == second["i"]  # one publish: a reader on both channels recognises the repeat
    assert {key: value for key, value in first.items() if key != "i"} == {"k": "started", "t": "t-1", "d": "ops"}


async def test_many_listeners_share_one_connection_and_a_channel_is_subscribed_once(server):
    bus = make(server)
    async with bus.subscribe(["a", "b"]), bus.subscribe(["a", "c"]), bus.subscribe(["a"]):
        assert len(server.pubsubs) == 1
        assert sorted(c for call in server.pubsubs[0].subscribe_calls for c in call) == ["a", "b", "c"]


async def test_a_channel_is_given_up_when_its_last_listener_leaves_and_the_connection_when_none_remain(server):
    bus = make(server)
    async with bus.subscribe(["a", "b"]):
        async with bus.subscribe(["a"]):
            pass
        assert server.pubsubs[0].unsubscribe_calls == []  # the first still listens on "a"
    pubsub = server.pubsubs[0]

    assert pubsub.closed
    async with bus.subscribe(["a"]):
        assert len(server.pubsubs) == 2  # a fresh connection, not the closed one


async def test_a_page_that_goes_away_mid_wait_still_gives_up_its_channels(server):
    bus = make(server)
    entered = asyncio.Event()

    async def page():
        async with bus.subscribe(["a"]) as sub:
            entered.set()
            await sub.next(30)

    task = asyncio.create_task(page())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert server.pubsubs[0].closed and bus._readers_by_channel == {}


async def test_a_reader_that_falls_behind_is_given_one_resync_in_place_of_its_backlog(server):
    bus = make(server, size=4)
    before = count(metrics.agent_hint_resync_total, reason="slow_reader")
    kept_up: list[Hint] = []

    async def drain(sub):
        while (hint := await sub.next(0.2)) is not None:
            kept_up.append(hint)

    async with bus.subscribe(["a"]) as slow, bus.subscribe(["a"]) as quick:
        drainer = asyncio.create_task(drain(quick))
        for number in range(10):
            await bus.publish(["a"], Hint("started", f"t-{number}", "ops"))
            await asyncio.sleep(0.01)  # the shared reader hands each one on, and the quick page takes it
        await drainer

        assert [hint.thread_id for hint in kept_up] == [f"t-{number}" for number in range(10)]  # a page that keeps up is unaffected by one that does not
        assert await slow.next(1) == Hint("resync")
        assert await slow.next(0.05) is None  # what came after it was dropped: the page refetches everything
        await bus.publish(["a"], STARTED)
        assert await slow.next(1) == STARTED  # reading the resync puts the reader back on the live stream

    assert count(metrics.agent_hint_resync_total, reason="slow_reader") == before + 1


async def test_a_dropped_connection_gives_every_listener_one_resync_and_the_hints_after_it(server):
    bus = make(server)
    before = count(metrics.agent_hint_resync_total, reason="broker_reconnected")
    async with bus.subscribe(["a"]) as one, bus.subscribe(["b"]) as two:
        server.pubsubs[0].fail_next = ConnectionError("connection reset")
        assert await one.next(1) == Hint("resync")
        assert await two.next(1) == Hint("resync")

        await bus.publish(["a"], STARTED)
        assert await one.next(1) == STARTED
        assert await two.next(0.05) is None

    assert count(metrics.agent_hint_resync_total, reason="broker_reconnected") == before + 2


@pytest.mark.parametrize(
    "garbage",
    [
        "not json",
        "[]",
        "null",
        json.dumps({"i": "x", "k": "resync", "t": "", "d": ""}),
        json.dumps({"i": "x", "k": "started", "t": 5, "d": "ops"}),
        json.dumps({"k": "started", "t": "t-1", "d": "ops"}),  # no publish id
        json.dumps({"t": "x"}),
    ],
)
async def test_a_message_that_is_not_a_hint_is_ignored_and_the_reader_goes_on(server, garbage):
    bus = make(server)
    async with bus.subscribe(["a"]) as sub:
        server.deliver("a", garbage)  # a `resync` is made here and never carried: a publisher cannot force one
        await bus.publish(["a"], STARTED)

        assert await sub.next(1) == STARTED


async def test_a_listener_that_cannot_subscribe_leaves_nothing_behind(server):
    bus = make(server)
    original = server.pubsub

    def failing():
        pubsub = original()
        pubsub.subscribe_error = ConnectionError("redis is down")
        return pubsub

    server.pubsub = failing  # type: ignore[method-assign]  # a server that is down when the first page listens
    with pytest.raises(ConnectionError):
        async with bus.subscribe(["a"]):
            pass

    assert bus._pubsub is None and bus._task is None and bus._readers_by_channel == {}


async def test_closing_the_bus_ends_the_reader_and_gives_the_connection_back(server):
    bus = make(server)
    async with bus.subscribe(["a"]):
        await bus.aclose()

    assert server.pubsubs[0].closed and bus._task is None
