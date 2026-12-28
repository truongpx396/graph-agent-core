"""The package's counters and its one histogram, on the OpenTelemetry API only (as packages/billing's metrics are).

A library depends on the API and records through whatever provider the process installed; the SDK, the exporter and `service.name` are the
host's. `get_meter` is a proxy until a provider exists, so import order does not matter and a process that never configures telemetry
records nothing. The meter scope is `connected_apps` with no version: a version would fork every series at every release.

Labels are bounded by construction: an app id from the catalog, a method, a tier and an outcome from a closed list. Never a tenant, a person
or an account (unbounded, and who connected what is the audit table's business, not a metric's).
"""
from opentelemetry import metrics as metrics_api

_meter = metrics_api.get_meter("connected_apps")

CONNECT = _meter.create_counter(
    "connected_apps_connect_total", description="Connect attempts by app, method (oauth2, secret) and outcome (connected, refused, failed)"
)
REFRESH = _meter.create_counter("connected_apps_refresh_total", description="Access-token refreshes by app and outcome (refreshed, refused, failed)")
REVOKE = _meter.create_counter("connected_apps_revoke_total", description="Revocations at the provider on disconnect, by app and outcome (revoked, failed, none)")
TOOL_CALLS = _meter.create_counter(
    "connected_apps_tool_calls_total", description="Tool calls through a connected account by app, tier and outcome (ok, refused, provider_error)"
)
TOOL_SECONDS = _meter.create_histogram("connected_apps_tool_seconds", unit="s", description="How long a provider call took, by app")
