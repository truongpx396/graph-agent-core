# Quickstart: Validate Connection Pooling, Profiling and Distributed Tracing

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

## Part 1: pooling and profiling (022)

> Tier 1 reads code and compose files. Only Tier 2 runs a statement through a pooler, and a light load does not show the failure this feature prevents (research, "Run").

### Tier 1: hermetic

```bash
pytest -q tests/core/test_pool_settings.py tests/core/test_pooler_safe_sql.py tests/core/test_compose_pooler.py \
  tests/platform/test_profiling.py tests/platform/test_sql_store.py tests/platform/test_self_healing_pool.py
```

**Expected** (observed 2026-12-27): `76 passed`.

| Requirement | Evidence |
|---|---|
| FR-001, FR-002 the pooler, its two databases, its hardening, the budget | `tests/core/test_compose_pooler.py` |
| FR-003 every pool | `tests/core/test_pool_settings.py` |
| User Story 2 no session state | `tests/core/test_pooler_safe_sql.py` |
| FR-004 profiling is optional and never raises | `tests/platform/test_profiling.py` |

### Tier 2: a real PgBouncer (Docker)

```bash
pytest -q tests/integration/test_pgbouncer.py -m integration
```

It uses the shipped service definition with prepared statements refused and three server connections for thirty clients. Its first test proves that the old settings fail there.

### Tier 3: manual

- **The pooler**: `make up`, then `make serve`; `GET /health/ready` is a 503 after `docker compose stop pgbouncer`.
- **The flame graph**: start the observability stack, set `PYROSCOPE_SERVER_ADDRESS`, send some turns and open the Pyroscope datasource in Grafana. Not done in a browser yet (T041).

### Troubleshooting

| You see | It means |
|---|---|
| `prepared statement "_pg3_1" does not exist` | a pool without `POOLER_SAFE_CONNECTION_KWARGS` |
| requests that fail after 30 s | no server connection came free; look for a long transaction (`PgBouncerClientsWaiting` fires first) |
| no profile, no error | the server was not ready when the SDK pushed; it drops those silently |

## Part 2: distributed tracing (024)

### Tier 1: hermetic

```bash
pytest -q tests/core/test_distributed_tracing.py tests/platform/test_client_spans.py tests/core/test_llm_tracing_client.py \
  tests/services/ml_service/test_tracing.py tests/services/ml_service/test_trace_from_the_app.py
make authlimit-test       # the Go side
```

**Expected** for the Python line (observed 2026-12-27): `42 passed`.

| Requirement | Evidence |
|---|---|
| 024-FR-001, 024-FR-002, 024-FR-004, 024-FR-008 one id, the queue, nothing private, the gateway | `tests/core/test_distributed_tracing.py`, `test_llm_tracing_client.py` |
| 024-FR-004, 024-FR-005, 024-FR-006 what a library's span keeps; who is sent a context | `tests/platform/test_client_spans.py` |
| User Story 024-1 the ML service's side | `tests/services/ml_service/test_tracing.py`, `test_trace_from_the_app.py` |

### Tier 2: real services (Docker)

```bash
pytest -q -m integration tests/integration/test_client_spans.py tests/integration/test_gateway_trace_context.py
```

A real Postgres and Redis; the shipped Caddy image with the real routing.

### Tier 3: manual

1. Start the app stack and the observability stack, and send a turn that uses a tool.
2. Take `X-Trace-Id` from the response. In Grafana, open it in the Tempo datasource, follow it to its logs, and search the same id in Langfuse.
3. Send a request with a `traceparent` of your own through the front door: the id in the response is not yours.

### Troubleshooting

| You see | It means |
|---|---|
| a trace that stops at the queue | the worker does not export; check its `OTEL_EXPORTER_OTLP_ENDPOINT` |
| an HTTP span called `external` | the host is not one the settings name; that is on purpose |
| two traces for one turn | the job ran again after a crash; the second links to the first |
