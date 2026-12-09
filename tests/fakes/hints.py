"""A fake for `HintBus` (`app/ports/outbound/hints.py`): an in-process bus with the real one's delivery rules (a hint is delivered once to each subscription that listens on
any of its channels; nothing is replayed to a later one), that records what was published and can be made to fail."""
import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from app.ports.outbound.hints import Hint, Subscription


class _Subscription:
    def __init__(self, channels: frozenset[str]) -> None:
        self.channels = channels
        self.queue: asyncio.Queue[Hint] = asyncio.Queue()

    async def next(self, timeout: float) -> Hint | None:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None


class InMemoryHintBus:
    def __init__(self) -> None:
        self.published: list[tuple[tuple[str, ...], Hint]] = []
        self.subscriptions: list[_Subscription] = []  # the open ones
        self.fail: Exception | None = None
        self.subscribed: list[tuple[str, ...]] = []  # the channels of every subscription ever opened, in order

    async def publish(self, channels: Sequence[str], hint: Hint) -> None:
        if self.fail is not None:
            raise self.fail
        self.published.append((tuple(channels), hint))
        for subscription in self.subscriptions:
            if subscription.channels & set(channels):
                subscription.queue.put_nowait(hint)

    @asynccontextmanager
    async def subscribe(self, channels: Sequence[str]) -> AsyncIterator[Subscription]:
        subscription = _Subscription(frozenset(channels))
        self.subscriptions.append(subscription)
        self.subscribed.append(tuple(channels))
        try:
            yield subscription
        finally:
            self.subscriptions.remove(subscription)
