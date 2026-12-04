"""The `ConnectorStore` adapter (`app/ports/outbound/connectors.py`) over the appdata Postgres: the `notification_connectors` table
(postgres-init/29-notification-connectors.sql).

Statements only. Every one filters on the tenant. The credential is selected by exactly two of them, `secret` and `for_delivery`; a list carries `right(secret, 4)` and
nothing else of it."""
from typing import Any

from app.platform.sql_store import get_connection
from app.ports.outbound.connectors import Connector, Delivery

_COLUMNS = "id, kind, name, right(secret, 4), domains, enabled, updated_by, updated_at"


def _connector(row: tuple[Any, ...]) -> Connector:
    return Connector(
        id=row[0], kind=row[1], name=row[2], secret_hint=row[3], domains=tuple(row[4]), enabled=row[5], updated_by=row[6], updated_at=row[7]
    )


class PgConnectorStore:
    async def for_tenant(self, tenant: str) -> list[Connector]:
        async with get_connection() as conn:
            cur = await conn.execute(f"SELECT {_COLUMNS} FROM notification_connectors WHERE tenant = %s ORDER BY created_at, id", (tenant,))
            return [_connector(row) for row in await cur.fetchall()]

    async def create(self, *, tenant: str, connector_id: str, kind: str, name: str, secret: str, domains: list[str], enabled: bool, principal: str) -> Connector:
        async with get_connection() as conn:
            cur = await conn.execute(
                "INSERT INTO notification_connectors (tenant, id, kind, name, secret, domains, enabled, created_by, updated_by) "
                f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}",
                (tenant, connector_id, kind, name, secret, domains, enabled, principal, principal),
            )
            row = await cur.fetchone()
            assert row is not None  # an INSERT ... RETURNING that succeeded returns its row
            return _connector(row)

    async def update(
        self, *, tenant: str, connector_id: str, name: str, secret: str | None, domains: list[str], enabled: bool, principal: str
    ) -> Connector | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE notification_connectors SET name = %s, secret = COALESCE(%s, secret), domains = %s, enabled = %s, updated_by = %s, updated_at = now() "
                f"WHERE tenant = %s AND id = %s RETURNING {_COLUMNS}",
                (name, secret, domains, enabled, principal, tenant, connector_id),
            )
            row = await cur.fetchone()
            return None if row is None else _connector(row)

    async def delete(self, tenant: str, connector_id: str) -> bool:
        async with get_connection() as conn:
            cur = await conn.execute("DELETE FROM notification_connectors WHERE tenant = %s AND id = %s", (tenant, connector_id))
            return cur.rowcount > 0

    async def secret(self, tenant: str, connector_id: str) -> Delivery | None:
        async with get_connection() as conn:
            cur = await conn.execute("SELECT id, kind, name, secret FROM notification_connectors WHERE tenant = %s AND id = %s", (tenant, connector_id))
            row = await cur.fetchone()
            return None if row is None else Delivery(*row)

    async def for_delivery(self, tenant: str, domain: str | None) -> list[Delivery]:
        # An empty `domains` is "every domain"; a notice that names no domain reaches only those connectors.
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT id, kind, name, secret FROM notification_connectors WHERE tenant = %s AND enabled "
                "AND (cardinality(domains) = 0 OR %s = ANY(domains)) ORDER BY created_at, id",
                (tenant, domain),
            )
            return [Delivery(*row) for row in await cur.fetchall()]
