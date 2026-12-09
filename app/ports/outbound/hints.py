"""Telling an open page that something changed in a conversation, so it can stop asking (specs/035; docs/RUNTIME_PATTERNS.md 168).

A page that wants to see another person's turn as it happens (a system run, a teammate's message, a pause answered from Slack) used to ask `GET /chat/sessions/{id}/live`
on a timer, and nearly every answer was "nothing". The worker that starts or ends a turn now says so once, and each API process passes that on to the pages that may read
the conversation.

A hint is a SIGNAL, never state: a kind and two ids. It carries no title, message, tool or argument, and the page asks the API, as itself, what it wants to know, so the
API's own check (`sessions.authorize`) stands behind the audience rule that chose who is told (`app/core/hint_audience.py`). Delivery is at most once and best effort: a
hint that is lost, or a reader that falls behind, costs the page a `resync` (refetch what it shows) and the slow poll it keeps as a safety net, never a wrong answer.
The adapter is `app/adapters/outbound/redis/hints.py`.
"""
from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from app.ports.slot import Slot

# started: a worker has begun a turn, resume or summary (its events are readable now). settled: it ended or paused. resync: hints may have been lost; refetch what you show.
HintKind = Literal["started", "settled", "resync"]


@dataclass(frozen=True)
class Hint:
    kind: HintKind
    thread_id: str = ""
    domain: str = ""


class Subscription(Protocol):
    async def next(self, timeout: float) -> Hint | None:
        """The next hint for the channels this subscription listens on, or None after `timeout` seconds with none. A reader that fell behind (its queue filled) or whose
        connection to the broker dropped and came back is given one `resync` in place of what it missed. Never raises for either."""
        ...


class HintBus(Protocol):
    async def publish(self, channels: Sequence[str], hint: Hint) -> None:
        """Sends `hint` to every listener on any of `channels`, once each. Raises when the broker cannot be reached; the caller counts that and carries on."""
        ...

    def subscribe(self, channels: Sequence[str]) -> AbstractAsyncContextManager[Subscription]:
        """Listens on `channels` for as long as the context is open. Many subscriptions in one process share one connection to the broker, so a thousand open pages
        are a thousand queues, not a thousand connections. Hints published before it opened are not replayed."""
        ...


hint_bus: Slot[HintBus] = Slot("hint_bus", HintBus)
