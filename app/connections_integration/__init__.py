"""The agent app's side of the connected apps boundary (specs/038), as `app/billing_integration` is billing's.

`packages/connections/src/connected_apps/` imports nothing from this app and is handed what it needs. This package is where the app hands it
over, and the only place in `app/` or `scripts/` that may import `connected_apps` (app/core/config.py's settings aside):
tests/connections/test_connections_core_boundary.py fails the build otherwise. A module that defines a tool never imports either; the tools
reach connected apps through a port (`app/ports/outbound/connected_apps.py`, delivery PR 4).

**The wiring.** Importing this package configures the package with the app's single appdata pool (`app.platform.sql_store.get_connection`),
Redis for the short-lived connect flows, and the app's `Settings` (which inherit `ConnectedAppsSettings`). `configure` stores references and
opens nothing, so doing it at import, as billing's integration does, is safe; nothing imports this package until the routes and the port
adapter do (delivery PRs 2 and 4).
"""
from contextlib import AbstractAsyncContextManager
from typing import Any

import connected_apps
from app.core.config import settings
from app.platform import redis_client, sql_store

# Every flow key the package writes is under this prefix, so it never collides with the queue's, the locks' or the Telegram bot's keys.
FLOW_KEY_PREFIX = "ca:flow:"


class _AppdataPool:
    def connection(self) -> AbstractAsyncContextManager[Any]:
        return sql_store.get_connection()


class RedisFlowStore:
    """A started connect, kept `ttl_seconds` and taken once: SET with EX, then GETDEL, which reads and deletes in one command, so a replayed
    callback (or two racing ones) finds the flow at most once."""

    async def put(self, key: str, value: str, ttl_seconds: int) -> None:
        await redis_client.get_client().set(FLOW_KEY_PREFIX + key, value, ex=ttl_seconds)

    async def peek(self, key: str) -> str | None:
        value = await redis_client.get_client().get(FLOW_KEY_PREFIX + key)
        return value if isinstance(value, str) else None

    async def take(self, key: str) -> str | None:
        value = await redis_client.get_client().getdel(FLOW_KEY_PREFIX + key)
        return value if isinstance(value, str) else None


connected_apps.configure(source=_AppdataPool(), flows=RedisFlowStore(), settings=settings)
