# Data Model: Connection Pooling, Profiling and Distributed Tracing

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27.

## Part 1: pooling and profiling (022)

No table; the entities are pools, a budget and a profile's labels.

### 1. Connection budget

| Quantity | Value | Where |
|---|---|---|
| Server connections per database | 15, plus a reserve of 3: the cap is 18 | `DEFAULT_POOL_SIZE`, `RESERVE_POOL_SIZE`, `MAX_DB_CONNECTIONS` in `deploy/{dev,prod}/infra.yml` |
| Databases behind the pooler | 2: `appdata`, `checkpointer` | `DATABASE_URLS` |
| Client connections accepted | 500 | `MAX_CLIENT_CONN` |
| Rule | `2 x cap + 30 <= max_connections` of Postgres | `tests/core/test_compose_pooler.py` |

### 2. Client pools

| Pool | Size | Prepared statements |
|---|---|---|
| appdata (`app/platform/sql_store.py`) | 1 to `APPDATA_POOL_MAX_SIZE` | off |
| checkpointer (`app/adapters/outbound/postgres/checkpointing.py`) | see the module | off |
| billing CLI (`packages/billing/`) | its own | off, set by the package itself |

`POOLER_SAFE_CONNECTION_KWARGS = {"prepare_threshold": None}`. In psycopg, `0` means "prepare at once", which is the opposite.

### 3. Life of a server connection

Lent to one client for one transaction, then returned. So nothing may be left on it: no session `SET`, advisory lock, `LISTEN` or temporary table.

| Wait | Ends after |
|---|---|
| a client waiting for a server connection | 30 s (`QUERY_WAIT_TIMEOUT`) |
| a transaction left open and idle | 60 s (`IDLE_TRANSACTION_TIMEOUT`) |

### 4. Profile

| Label | Value |
|---|---|
| `service` (the application name) | the process |
| `domain` | `AGENT_DOMAIN`, or several joined as `a+b` |
| `replica` | the host name |

Never a tenant, a principal or a thread id.

### 5. Settings

| Setting | Default | Meaning |
|---|---|---|
| `APPDATA_POOL_MAX_SIZE` | `10` | client connections per process |
| `PYROSCOPE_SERVER_ADDRESS` | empty | empty: the SDK is never imported |
| `PYROSCOPE_SAMPLE_RATE` | `100` | samples per second |

### 6. Metrics and alerts

`agent_profiling_start_failures_total{reason}` (`sdk_missing`, `configure_failed`). From the exporter: `pgbouncer_up`, `pgbouncer_pools_client_waiting_connections`,
`pgbouncer_pools_client_maxwait_seconds`, which the alerts `PgBouncerDown`, `PgBouncerClientsWaiting` and `PgBouncerMaxWait` read.

## Part 2: distributed tracing (024)

No table; one field in a queued job.

### 1. Ids

| Id | Means | Where |
|---|---|---|
| `trace_id` | one request, end to end | log lines, `X-Trace-Id`, Tempo, Langfuse |
| `span_id` | one step of it | log lines, Tempo |
| `request_id` | one job | `X-Request-Id` |
| `thread_id` | one conversation; joins a turn to its later approval | log lines, spans |

### 2. Spans

| Span | Made by | Attributes |
|---|---|---|
| the request | the API | `http.route`, `http.request.method`, `url.path`, `http.response.status_code` |
| the job | a worker | `agent.job.kind`, `agent.domain`, `agent.request_id`, and the conversation's ids |
| `node <name>` | the graph | `agent.node`; `agent.paused` when the graph stopped for a person |
| `chat <alias>` | the callback handler | `gen_ai.operation.name`, `gen_ai.request.model`, input and output token counts |
| `execute_tool <name>` | the callback handler | `gen_ai.operation.name`, `gen_ai.tool.name` |
| `postgresql …`, `redis …` | a library | the store, the address, the statement with placeholders, at most 1,000 characters |
| `<method> <service> <path>` | a library | method, status, `peer.service`; the path only for a service the settings name, else `external` |
| the front door's | Caddy, authlimit | route class, outcome, reason, status |
| the ML service's | itself | route, status, model, number of items |

An error is `error.type` (its class) and a status, with no message.

### 3. The job's carrier

`trace_context` in a queued job's payload: the W3C headers of the request that published it. A job run again uses them as a link and not as a parent.

### 4. Settings

| Setting | Default |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | see `.env.example`; no endpoint, no export |
| `OTEL_TRACES_SAMPLE_RATIO` | `1.0`; read by the API and by Caddy |

Retention: 7 days in Tempo.
