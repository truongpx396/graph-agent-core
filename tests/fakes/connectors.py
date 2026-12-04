"""Fakes for `ConnectorStore` and `ConnectorSink` (`app/ports/outbound/connectors.py`), with the store's one rule that matters: nothing is read or changed across tenants."""
from datetime import UTC, datetime
from typing import Any

from app.ports.outbound.connectors import Connector, Delivery, DeliveryError


class InMemoryConnectorStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.fail: Exception | None = None

    def _view(self, tenant: str, row: dict[str, Any]) -> Connector:
        return Connector(row["id"], row["kind"], row["name"], row["secret"][-4:], tuple(row["domains"]), row["enabled"], row["updated_by"], row["updated_at"])

    async def for_tenant(self, tenant: str) -> list[Connector]:
        if self.fail is not None:
            raise self.fail
        return [self._view(tenant, row) for (t, _), row in self.rows.items() if t == tenant]

    async def create(self, *, tenant: str, connector_id: str, kind: str, name: str, secret: str, domains: list[str], enabled: bool, principal: str) -> Connector:
        row = {"id": connector_id, "kind": kind, "name": name, "secret": secret, "domains": list(domains), "enabled": enabled, "updated_by": principal, "updated_at": datetime.now(UTC)}
        self.rows[(tenant, connector_id)] = row
        return self._view(tenant, row)

    async def update(
        self, *, tenant: str, connector_id: str, name: str, secret: str | None, domains: list[str], enabled: bool, principal: str
    ) -> Connector | None:
        row = self.rows.get((tenant, connector_id))
        if row is None:
            return None
        row.update(name=name, domains=list(domains), enabled=enabled, updated_by=principal, updated_at=datetime.now(UTC))
        if secret is not None:
            row["secret"] = secret
        return self._view(tenant, row)

    async def delete(self, tenant: str, connector_id: str) -> bool:
        return self.rows.pop((tenant, connector_id), None) is not None

    async def secret(self, tenant: str, connector_id: str) -> Delivery | None:
        row = self.rows.get((tenant, connector_id))
        return None if row is None else Delivery(row["id"], row["kind"], row["name"], row["secret"])

    async def for_delivery(self, tenant: str, domain: str | None) -> list[Delivery]:
        if self.fail is not None:
            raise self.fail
        return [
            Delivery(row["id"], row["kind"], row["name"], row["secret"])
            for (t, _), row in self.rows.items()
            if t == tenant and row["enabled"] and (not row["domains"] or domain in row["domains"])
        ]


class RecordingConnectorSink:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.refuse: dict[str, str] = {}  # secret -> the DeliveryError text it answers with

    async def deliver(self, kind: str, secret: str, text: str) -> None:
        if secret in self.refuse:
            raise DeliveryError(self.refuse[secret])
        self.sent.append((kind, secret, text))
