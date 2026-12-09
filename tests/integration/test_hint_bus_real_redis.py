"""The hint bus against a real Redis (specs/035; app/adapters/outbound/redis/hints.py): what `tests/adapters/outbound/redis/test_hints_bus.py` can only assume of a fake.

Three things need a server: that two bus instances (two API processes) each hear a publish from a third client (a worker), that a listener on two channels the same hint went
to is given it once, and, the one that decides whether the design holds, that after the server drops the bus's connection redis-py subscribes again by itself, every reader is
told to refetch, and hints flow again.
"""
import asyncio
import uuid

import pytest
import redis.asyncio as redis

from app.adapters.outbound.redis.hints import RedisHintBus
from app.core import hint_audience
from app.ports.outbound.hints import Hint
from tests.containers import ensure_redis

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def redis_url():
    return ensure_redis()["redis_url"]


@pytest.fixture
async def client(redis_url):
    name = f"hint-test-{uuid.uuid4().hex}"
    connected = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=None, client_name=name)
    connected.test_name = name  # type: ignore[attr-defined]  # so a test can find this client's own connections
    yield connected
    await connected.aclose()


@pytest.fixture
def channel():
    return hint_audience.person_channel("acme", uuid.uuid4().hex)  # unique per test: the container is shared, and so is every channel on it


STARTED = Hint("started", "t-1", "ops")


async def test_every_process_listening_on_a_channel_hears_a_publish_from_another_client(client, channel, redis_url):
    other = redis.Redis.from_url(redis_url, decode_responses=True, socket_timeout=None)
    one, two = RedisHintBus(client), RedisHintBus(other)
    try:
        async with one.subscribe([channel]) as heard_by_one, two.subscribe([channel]) as heard_by_two:
            await RedisHintBus(client).publish([channel], STARTED)

            assert await heard_by_one.next(5) == STARTED
            assert await heard_by_two.next(5) == STARTED
    finally:
        await one.aclose()
        await two.aclose()
        await other.aclose()


async def test_a_listener_on_both_channels_a_hint_went_to_is_given_it_once(client, channel):
    team = hint_audience.domain_channel("acme", uuid.uuid4().hex)
    bus = RedisHintBus(client)
    try:
        async with bus.subscribe([channel, team]) as sub:
            await bus.publish([channel, team], STARTED)

            assert await sub.next(5) == STARTED
            assert await sub.next(0.3) is None
    finally:
        await bus.aclose()


async def test_a_channel_nobody_listens_on_is_unsubscribed_on_the_server(client, channel):
    bus = RedisHintBus(client)
    try:
        async with bus.subscribe([channel]):
            assert dict(await client.pubsub_numsub(channel))[channel] == 1
        assert dict(await client.pubsub_numsub(channel))[channel] == 0
    finally:
        await bus.aclose()


async def _pubsub_connection_ids(client) -> list[str]:
    listing = await client.client_list(_type="pubsub")
    return [entry["id"] for entry in listing if entry.get("name") == client.test_name]


async def test_after_the_server_drops_the_connection_every_reader_is_told_to_refetch_and_hints_flow_again(client, channel):
    other = hint_audience.person_channel("acme", uuid.uuid4().hex)
    bus = RedisHintBus(client)
    try:
        async with bus.subscribe([channel]) as one, bus.subscribe([other]) as two:
            await bus.publish([channel], STARTED)
            assert await one.next(5) == STARTED  # the connection works

            ids = await _pubsub_connection_ids(client)
            assert len(ids) == 1  # two readers, one connection
            await client.client_kill_filter(_id=ids[0])  # the server hangs up on it

            assert await one.next(10) == Hint("resync")
            assert await two.next(10) == Hint("resync")

            for _ in range(50):  # redis-py subscribes again on its own; the first publish can beat it
                await bus.publish([channel], STARTED)
                if (hint := await one.next(0.2)) == STARTED:
                    break
            else:
                pytest.fail("no hint arrived after the connection was dropped")
            assert hint == STARTED
            assert await two.next(0.2) is None
    finally:
        await bus.aclose()


async def test_a_reader_of_a_connection_that_was_closed_for_lack_of_listeners_starts_a_new_one(client, channel):
    bus = RedisHintBus(client)
    try:
        async with bus.subscribe([channel]):
            pass
        assert await _pubsub_connection_ids(client) == []  # nobody listens: no connection held

        async with bus.subscribe([channel]) as sub:
            await bus.publish([channel], STARTED)
            assert await asyncio.wait_for(sub.next(5), 6) == STARTED
    finally:
        await bus.aclose()
