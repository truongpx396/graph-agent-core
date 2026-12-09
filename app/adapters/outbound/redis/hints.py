"""The `HintBus` over Redis Pub/Sub (`app/ports/outbound/hints.py`, specs/035, docs/RUNTIME_PATTERNS.md 168).

Publishing is one `PUBLISH` per channel. Listening is the part that has to scale: a Pub/Sub connection that is subscribed can do nothing else, so a connection per open
page would be a connection per tab on the queue's Redis. Instead each process holds ONE, a reader task owns it, and a page is only a bounded queue in this process:
`subscribe` adds the channels it needs (a channel is `SUBSCRIBE`d when its first listener arrives and `UNSUBSCRIBE`d when its last one leaves), and the reader hands each
message to the queues of that channel's listeners. With no listeners the connection is closed.

Pub/Sub is at-most-once, which is right for a signal the page can recompute: nothing is stored on the queue's Redis (whose `noeviction` memory a stream of hints would
fill), and a hint a reader could not take is replaced by ONE `resync`, the instruction to refetch what it shows. A reader falls behind when its queue is full (a stalled
tab), and EVERY reader is sent a `resync` when the connection to Redis drops and comes back, since redis-py resubscribes on reconnect but the messages sent in between
are gone (`agent_hint_resync_total` counts both).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections import deque
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as redis

from app.core import metrics
from app.core.config import HINTS_QUEUE_SIZE
from app.platform.redis_client import UNAVAILABLE_ERRORS, get_client
from app.ports.outbound.hints import Hint, Subscription

logger = logging.getLogger(__name__)

_READ_SECONDS = 1.0  # how long the reader waits for a message before it looks again (it is the longest a closing process waits for it)
_RETRY_SECONDS = 1.0  # between attempts while Redis is unreachable


def _encode(hint: Hint) -> str:
    # `i` names the publish, not the channel: a person who listens on two channels the same hint went to (the owner of a team conversation who is also one of its
    # approvers) is sent it twice by Redis, and is given it once.
    return json.dumps({"i": uuid.uuid4().hex, "k": hint.kind, "t": hint.thread_id, "d": hint.domain})


def _decode(raw: Any) -> tuple[str, Hint] | None:
    """The publish id and the hint in a message, or None for anything that is not one: what the channel carries is not trusted to be well formed."""
    try:
        body = json.loads(raw)
        hint_id, kind, thread_id, domain = body["i"], body["k"], body["t"], body["d"]
    except (TypeError, ValueError, KeyError):
        return None
    if not isinstance(hint_id, str) or kind not in ("started", "settled") or not isinstance(thread_id, str) or not isinstance(domain, str):
        return None  # `resync` is made here, never carried
    return hint_id, Hint(kind, thread_id, domain)


class _Reader(Subscription):
    """One listener: a bounded queue the shared reader puts hints on."""

    def __init__(self, channels: frozenset[str], size: int) -> None:
        self.channels = channels
        self._queue: asyncio.Queue[Hint] = asyncio.Queue(maxsize=size)
        self._resync_queued = False
        self._recent: deque[str] = deque(maxlen=16)  # the last publishes given to this reader: the same one arriving on a second channel is dropped

    def put(self, hint_id: str, hint: Hint) -> None:
        if hint_id in self._recent:
            return
        self._recent.append(hint_id)
        if self._resync_queued:
            return  # the page refetches everything when it reads the resync: what comes after it adds nothing
        try:
            self._queue.put_nowait(hint)
        except asyncio.QueueFull:
            self.resync("slow_reader")

    def resync(self, reason: str) -> None:
        if self._resync_queued:
            return
        while not self._queue.empty():
            self._queue.get_nowait()
        self._queue.put_nowait(Hint("resync"))
        self._resync_queued = True
        metrics.agent_hint_resync_total.labels(reason=reason).inc()

    async def next(self, timeout: float) -> Hint | None:
        try:
            hint = await asyncio.wait_for(self._queue.get(), timeout)
        except TimeoutError:
            return None
        if hint.kind == "resync":
            self._resync_queued = False
        return hint


class RedisHintBus:
    def __init__(self, client: redis.Redis | None = None, queue_size: int | None = None) -> None:
        self._client = client
        self._queue_size = queue_size or HINTS_QUEUE_SIZE
        self._readers_by_channel: dict[str, set[_Reader]] = {}
        self._pubsub: Any = None
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def _redis(self) -> redis.Redis:
        return self._client or get_client()

    async def publish(self, channels: Sequence[str], hint: Hint) -> None:
        payload = _encode(hint)
        async with self._redis().pipeline(transaction=False) as pipe:  # one round trip for the owner's channel and the domain's
            for channel in channels:
                pipe.publish(channel, payload)
            await pipe.execute()

    @asynccontextmanager
    async def subscribe(self, channels: Sequence[str]) -> AsyncIterator[Subscription]:
        reader = _Reader(frozenset(channels), self._queue_size)
        await self._attach(reader)
        try:
            yield reader
        finally:
            # Shielded: a page that goes away cancels its handler, and the channel must still be given up or the connection keeps a subscription nobody reads.
            await asyncio.shield(self._detach(reader))

    async def _attach(self, reader: _Reader) -> None:
        async with self._lock:
            if self._pubsub is None:
                self._pubsub = self._redis().pubsub()
            new = [c for c in reader.channels if c not in self._readers_by_channel]
            if new:
                try:
                    await self._pubsub.subscribe(*new)
                except BaseException:
                    if not self._readers_by_channel:
                        await self._stop()  # Redis was unreachable on the first listener: leave nothing half-made behind
                    raise
            for channel in reader.channels:
                self._readers_by_channel.setdefault(channel, set()).add(reader)
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._read())

    async def _detach(self, reader: _Reader) -> None:
        async with self._lock:
            gone = []
            for channel in reader.channels:
                readers = self._readers_by_channel.get(channel)
                if readers is None:
                    continue
                readers.discard(reader)
                if not readers:
                    del self._readers_by_channel[channel]
                    gone.append(channel)
            if self._pubsub is not None and gone:
                with contextlib.suppress(*UNAVAILABLE_ERRORS):  # a dead connection holds no subscription to give up; the next one starts from what is registered
                    await self._pubsub.unsubscribe(*gone)
            if not self._readers_by_channel:
                await self._stop()

    async def _stop(self) -> None:
        task, pubsub, self._task, self._pubsub = self._task, self._pubsub, None, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if pubsub is not None:
            with contextlib.suppress(*UNAVAILABLE_ERRORS):
                await pubsub.aclose()

    async def aclose(self) -> None:
        """Ends the reader and gives the connection back. For where the process stops; open readers are simply left with nothing more to receive."""
        async with self._lock:
            self._readers_by_channel.clear()
            await self._stop()

    async def _read(self) -> None:
        """The one reader: messages in, queues out, for as long as anyone listens. It survives anything a message or the connection does."""
        lost = False
        while True:
            pubsub = self._pubsub
            if pubsub is None:
                return
            try:
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=_READ_SECONDS)
            except UNAVAILABLE_ERRORS as exc:
                # The next call reconnects and subscribes again (redis-py's `on_connect`); what was published meanwhile is gone.
                lost = True
                logger.warning("hint_bus_unavailable", extra={"error_class": type(exc).__name__})
                await asyncio.sleep(_RETRY_SECONDS)
                continue
            if lost:
                lost = False
                for readers in list(self._readers_by_channel.values()):
                    for reader in readers:
                        reader.resync("broker_reconnected")
            if message is None or message.get("type") != "message":
                continue
            try:
                decoded = _decode(message.get("data"))
                if decoded is not None:
                    for reader in list(self._readers_by_channel.get(message.get("channel"), ())):
                        reader.put(*decoded)
            except Exception as exc:  # noqa: BLE001 - one bad message must not end the reader every open page shares
                logger.warning("hint_bus_message_failed", extra={"error_class": type(exc).__name__})
