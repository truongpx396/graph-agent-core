"""The ops copilot's data: incidents it logs, and the operational metrics it reads.

Incidents are each tenant's own (postgres-init/34-ops-incidents-tenant.sql, docs/ACCESS_PATTERNS.md 155), written exactly-once at the row level by `tool_call_id`
(`app/domains/ops/store.py`). Metrics come from the Prometheus this repo ships (`app/domains/ops/metrics_client.py`); a reading that cannot be had is
`None` ("unknown"), never an exception, so one dead query does not fail a whole digest. The thresholds and what counts as an anomaly are the domain's
(`app/domains/ops/metric_checks.py`, the same expressions `observability/prometheus/alerts.yml` pages on).
"""
from __future__ import annotations

from typing import Any, Protocol

from app.ports.slot import Slot


class IncidentStore(Protocol):
    async def log_incident(self, tenant: str, opened_by: str, summary: str, detail: str | None, tool_call_id: str | None = None) -> int: ...

    async def list_recent_incidents(self, tenant: str, limit: int = 10, status: str | None = None) -> list[dict[str, Any]]: ...

    async def resolve_incident(self, tenant: str, incident_id: int, resolution: str) -> bool:
        """True if this tenant has the incident. Another tenant's number is answered as no such incident."""
        ...


class MetricsReader(Protocol):
    async def fetch_readings(self) -> dict[str, float | None]:
        """`{check name: value}` for every check, run concurrently; `None` for a reading that failed or has no data."""
        ...


incident_store: Slot[IncidentStore] = Slot("incident_store", IncidentStore)
metrics_reader: Slot[MetricsReader] = Slot("metrics_reader", MetricsReader)
