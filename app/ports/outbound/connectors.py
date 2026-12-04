"""Connectors: where a tenant's critical notices are sent, and how one is sent (specs/029; docs/CHANNEL_PATTERNS.md 137).

Two ports. `ConnectorStore` keeps what a person configured on the Connectors page (`app/adapters/outbound/postgres/connectors.py`); `ConnectorSink` delivers one
text to one connector (`app/adapters/outbound/notify/slack.py`). The rules (who may change one, what a Slack URL must look like, how many a tenant may have) are the
application's (`app/agent/runtime/connectors.py`), not either port's.

The secret (a Slack webhook URL) leaves the store in ONE method, `for_delivery`, which the team channel calls; every other read carries `secret_hint`, its last four
characters, so a page can say "…a1b2" and nothing can read a credential back out through the API. Every method takes the tenant and filters on it in the statement.
Methods raise when the store cannot be reached.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.ports.slot import Slot


@dataclass(frozen=True)
class Connector:
    id: str
    kind: str
    name: str
    secret_hint: str
    domains: tuple[str, ...]  # empty: every domain
    enabled: bool
    updated_by: str
    updated_at: datetime


@dataclass(frozen=True)
class Delivery:
    """What the team channel needs to send one notice: the credential, and a name for the log. Never put in a response or a log line."""

    id: str
    kind: str
    name: str
    secret: str


class DeliveryError(RuntimeError):
    """A notice that did not arrive. The text is written to be shown to a person: it names a status or a failure's class, never the credential."""


class ConnectorStore(Protocol):
    async def for_tenant(self, tenant: str) -> list[Connector]:
        """The tenant's connectors, oldest first."""
        ...

    async def create(self, *, tenant: str, connector_id: str, kind: str, name: str, secret: str, domains: list[str], enabled: bool, principal: str) -> Connector:
        ...

    async def update(
        self, *, tenant: str, connector_id: str, name: str, secret: str | None, domains: list[str], enabled: bool, principal: str
    ) -> Connector | None:
        """Changes one connector of this tenant; `secret` None keeps the stored one. None when the tenant has no such connector (another tenant's id reads as absent)."""
        ...

    async def delete(self, tenant: str, connector_id: str) -> bool:
        """True when a row was removed."""
        ...

    async def secret(self, tenant: str, connector_id: str) -> Delivery | None:
        """One connector with its credential, for the test button. None when the tenant has no such connector."""
        ...

    async def for_delivery(self, tenant: str, domain: str | None) -> list[Delivery]:
        """The enabled connectors a notice from `domain` goes to: those that name it, and those that name none."""
        ...


class ConnectorSink(Protocol):
    async def deliver(self, kind: str, secret: str, text: str) -> None:
        """Sends `text` through one connector. Raises `DeliveryError` when it was not delivered; the caller decides what a failure means (a test says so, the team channel counts it)."""
        ...


connector_store: Slot[ConnectorStore] = Slot("connector_store", ConnectorStore)
connector_sink: Slot[ConnectorSink] = Slot("connector_sink", ConnectorSink)
