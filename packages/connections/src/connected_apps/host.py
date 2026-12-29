"""What a host hands the package, once, at start-up (specs/038 data-model.md, "The package's host seam").

The package opens no pool, reads no connection string and picks no key-value store of its own: the host owns those, as it owns them for
everything else it runs. `configure` stores what it is given and opens nothing, so calling it at import time (as the agent app's
`app/connections_integration` does) is safe and may be repeated.

Unconfigured, every accessor below raises `ConnectionsNotConfiguredError`. A miss is a loud failure, never a default database.

Imports nothing from the host (tests/test_boundary.py).
"""
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from connected_apps.settings import ConnectedAppsSettings

if TYPE_CHECKING:
    import httpx
    import psycopg


class ConnectionsNotConfiguredError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("connected_apps is not configured: the host must call connected_apps.configure(...) at start-up")


class ConnectionSource(Protocol):
    """The host's pooled connection. One `async with` is one transaction: commit on a clean exit, roll back when the block raised."""

    def connection(self) -> "AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]": ...


class FlowStore(Protocol):
    """Where a started connect waits for its callback, briefly and once."""

    async def put(self, key: str, value: str, ttl_seconds: int) -> None: ...

    async def peek(self, key: str) -> str | None:
        """Read it and leave it: a page that lists what can be chosen may be loaded twice."""
        ...

    async def take(self, key: str) -> str | None:
        """Get and delete, atomically: a second take of the same key gets None (a replayed callback finds nothing)."""
        ...


@dataclass(frozen=True)
class Identity:
    """Who is asking, as the host verified it. The package never reads an identity from a request body or a tool argument."""

    tenant: str
    principal: str
    can_manage_team: bool  # the host decides who may connect, rename or remove the team's accounts
    system_run: bool = False  # a run with no person behind it may use only team connections


@dataclass(frozen=True)
class _Host:
    source: ConnectionSource
    flows: FlowStore
    settings: ConnectedAppsSettings
    transport: "httpx.AsyncBaseTransport | None"


_host: _Host | None = None


def configure(
    source: ConnectionSource,
    flows: FlowStore,
    settings: ConnectedAppsSettings | None = None,
    transport: "httpx.AsyncBaseTransport | None" = None,
) -> None:
    """Hand the package its database, its flow store and its settings. `settings` left out is read from the environment now, so a bad value
    fails here. `transport` is for tests: every provider call goes through it instead of the network."""
    global _host
    _host = _Host(source=source, flows=flows, settings=settings if settings is not None else ConnectedAppsSettings(), transport=transport)


def unconfigure() -> None:
    """Forget what `configure` was given (tests, and a host shutting the feature off)."""
    global _host
    _host = None


def _current() -> _Host:
    if _host is None:
        raise ConnectionsNotConfiguredError
    return _host


def connection() -> "AbstractAsyncContextManager[psycopg.AsyncConnection[Any]]":
    return _current().source.connection()


def flows() -> FlowStore:
    return _current().flows


def settings() -> ConnectedAppsSettings:
    return _current().settings


def transport() -> "httpx.AsyncBaseTransport | None":
    return _current().transport
