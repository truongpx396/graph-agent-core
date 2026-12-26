# Feature Specification: Connection Pooling, Profiling and Distributed Tracing

**Feature Branches**: `infra/pgbouncer-and-pyroscope` (#232), `feat/distributed-tracing` (#308), and its follow-ups (#342, #343)

**Created**: 2026-11-04 (022), 2026-11-27 (024)

**Covers**: specs/022 and specs/024: what the processes run on, and how an operator sees where time and CPU go. Ids of 024 carry their number (`024-FR-001`); an id without one is 022's
([how grouped specs work](../README.md#grouped-specs)). 024 was one file: on 2026-12-27 its decision tables moved unchanged to [research.md](research.md), and its stories and numbered
requirements were reconstructed from it and its PRs.

| Part | Status | Input |
|---|---|---|
| 1. Pooling and profiling (022) | below | below |
| 2. Distributed tracing (024) | Implemented. Verified hermetically and with the repository's collector and Tempo configs in throwaway containers; not run on the live stack or deployed | "I only see x-request-id, not a tracing id?" Then: build real tracing, and make sure it is not confused or mixed with Langfuse's trace id |

**Status**: Implemented in one PR at the maintainer's request that PgBouncer and Pyroscope not be split. Verified against a real PgBouncer, Postgres, exporter and Pyroscope server in Docker (research.md); nothing has been deployed (the app never has been).

**Input**: "Should I apply PgBouncer and Pyroscope to profile the app?" The first answer was "not yet, and for neither is it the fix for a problem you have": nothing is deployed, and a profile of an I/O-bound worker mostly shows `await`. The maintainer then asked for both, the way a professional team builds them.

## Why

1. **The database connection count scales with the replica count, and nothing bounds it.** Every process that runs the graph holds two pools (appdata 10, checkpointer 10); `WORKER_CONCURRENCY.md` shows 100 `max_connections` fit about four processes before LiteLLM and Langfuse take their share, and exhaustion looks like an empty answer inside a 200 SSE stream.
2. **The pools were not written for a pooler.** The checkpointer sets `prepare_threshold: 0`, which in psycopg 3 means *prepare every query on its first run* (only `None` disables it); behind a transaction pooler that fails at random (`prepared statement "_pg3_1" does not exist`). The appdata pool uses the default of 5 and fails the same way under load. Neither was visible because nothing ran through a pooler.
3. **There is no way to see where CPU goes.** Metrics say a turn was slow, not which function. The two places that can be CPU-bound (ingest extraction, a blocking call on the API's event loop) are exactly where a flame graph answers a question a counter cannot.

### Tracing (024)

A turn crosses the HTTP API, a Redis stream, a worker, a graph of about a dozen nodes and several model and tool calls. Logs (RUNTIME_PATTERNS.md 112) answer *what happened to this request*; nothing answered *where its time went*. Langfuse records what the model saw, not the queue wait or the node timings, and gave its trace a random id that appeared in no log.

## User Scenarios & Testing

### User Story 1 - The connection budget stops depending on replicas (P1)
**Acceptance**: (1) many client connections multiplex over a fixed, small number of server connections (measured: 150 concurrent transactions from 150 client connections used 5 server connections); (2) the cap is a tested invariant, `2 x max_db_connections + 30 <= max_connections`; (3) the readiness check goes through the pooler, so a dead pooler is a 503; (4) the pooler and its exporter run with the repo's hardening (read-only root, no capabilities, no new privileges).

### User Story 2 - The app is correct behind the pooler (P1)
**Acceptance**: (1) both pools, and the billing CLI's, disable client-side prepared statements, and a test through a real PgBouncer with `max_prepared_statements=0` fails if any of them does not; (2) no module of `app/` or `packages/billing` uses session state a transaction pooler would carry from one tenant's transaction to the next (a static scan with its own tests); (3) the appdata pool size is a setting.

### User Story 3 - An operator can see the flame graph (P2)
**Acceptance**: (1) with `PYROSCOPE_SERVER_ADDRESS` set, the API, the agent workers and the ingest worker push CPU profiles tagged `service`, `domain` and `replica`; (2) blank, the SDK is never imported; (3) Grafana has the datasource; (4) profiles carry no tenant, principal or thread id.

### User Story 4 - Neither can take the app down (P1)
**Acceptance**: (1) a missing SDK, a failing `configure` or an unreachable server leaves the process running (measured: startup 13 ms, no delay at shutdown); (2) the one failure the app can see is counted, `agent_profiling_start_failures_total`; (3) the pooler being saturated or down pages (`PgBouncerDown`, `PgBouncerClientsWaiting`, `PgBouncerMaxWait`).

### User Story 024-1 - See where a slow turn spent its time (Priority: P1)

An operator opens one trace and sees the queue wait, each graph node, each model and tool call, and the statements and calls under them.

**Acceptance Scenarios**:

1. **Given** a turn sent over HTTP and run by a worker, **When** its trace is opened, **Then** both processes are in one tree.
2. **Given** a turn that streams 500 tokens, **Then** the trace is still readable: publishing a token makes no span.

### User Story 024-2 - Go from one record to the others with one id (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a response, **When** its `X-Trace-Id` is searched, **Then** the log lines, the trace and the Langfuse record of that turn have the same id.
2. **Given** a turn run again after a crash, **Then** it has its own trace, linked to the first.

### User Story 024-3 - A trace leaks nothing (Priority: P1)

**Acceptance Scenarios**:

1. **Given** any turn, **Then** no question, argument, answer, exception message, principal, query string or address is in any span.
2. **Given** a caller who sends a `traceparent`, **Then** it is not used.

### Edge Cases (024)

- An approval answered hours later is a new request and a new trace; the conversation id joins them.
- A health probe or a scrape makes no trace.
- A span above which there is none (an idle worker's poll) is not made.

## Requirements

- **FR-001** PgBouncer 1.26, transaction mode, in front of `appdata` and `checkpointer` only, in the dev and production compose files; LiteLLM, Langfuse, migrations and init scripts stay on Postgres directly. **FR-002** Images pinned by digest; the pooler, exporter and Pyroscope server hardened where their write paths were checked. **FR-003** `APPDATA_POOL_MAX_SIZE` in `Settings` and `.env.example`; `prepare_threshold=None` on every app pool.
- **FR-004** `app/core/profiling.py::start_profiling(service)` next to `configure_telemetry` in the three long-lived entrypoints; off unless `PYROSCOPE_SERVER_ADDRESS` is set. **FR-005** Pyroscope in both observability stacks, its port opened to the VPC only, a Grafana datasource.
- **FR-006** pgbouncer-exporter scraped in dev and, through the app droplet's collector, in production; three alerts.
- **FR-007** Each new degrade path has a metric; each new setting is in `.env.example`; patterns, README and `WORKER_CONCURRENCY.md` say what is and is not verified.

### Tracing (024)

*(Numbered on 2026-12-27; each restates a decision recorded in [research.md](research.md).)*

- **024-FR-001** One id: the W3C trace id is `trace_id` on a log line, `X-Trace-Id` on a response, and the turn's Langfuse trace id.
- **024-FR-002** A queued job carries the context of the request that published it; the worker's spans join that trace, except for a job run again, which starts a linked one.
- **024-FR-003** A client's trace context is never used. The API believes one only on a request whose identity the front door signed, in identity mode; every site removes a client's before anything reads it.
- **024-FR-004** A span holds names, timings, counts, ids and an error's class. Never text, arguments, results, exception messages, the principal, a query string or a path of a host the settings do not name.
- **024-FR-005** Library instrumentation is rebuilt from an allow-list before export.
- **024-FR-006** `traceparent` leaves the app only towards a service that reads it.
- **024-FR-007** Our own tracer provider, never the global one.
- **024-FR-008** The model gateway is never sent a trace id of ours.
- **024-FR-009** A trace is exported whole or not at all, by one ratio.
- **024-FR-010** Tracing is best effort: a collector that is down changes no answer.

### What a trace holds

`POST /chat/stream/queued` → `agent_job turn` (worker) → one `node <name>` per graph node → `chat <alias>` (token counts) and `execute_tool <name>`. An ingest upload continues into `ingest_job`. Under each of these, since the change below: the Postgres statements, Redis commands, HTTP calls and MinIO operations it made.

## Success criteria
SC-001 The integration test fails against a real PgBouncer with each pool's fix removed, one at a time (plan.md). SC-002 `make lint`, `make typecheck` and the hermetic suite are green. SC-003 `ENGINEERING_PATTERNS.md` 95 states the two findings (the `0` that means "always", and a profiler that is silent when its server is not ready).

### Tracing (024)

- One request's spans share one trace id across the API and worker, and every log line of it carries that id (`tests/core/test_distributed_tracing.py`).
- No question, argument, answer or principal appears in any span (same test).
- A real Postgres and Redis: pooled statements, the checkpointer's writes and an async pipeline are spans, with no value in them (`tests/integration/test_client_spans.py`).
- The shipped Caddy image with the shared routing passes on no client's trace context and gives the check and the API the same new one (`tests/integration/test_gateway_trace_context.py`).
- Run once by hand, 2026-12-01, in throwaway containers (the real routing, a built authlimit, the API in identity mode, the repository's collector config): one trace of 12 spans in `caddy-gateway`, `authlimit` and `agent-core-api`; a forged id was not used.
- With the repository's `otel-collector` and `tempo` configs, a turn exported over OTLP is one tree of 17 spans in two services, opens in the provisioned Grafana datasource and offers its logs.

## Assumptions

- The app owns the SQL of `appdata` and `checkpointer`, so it can promise a transaction pooler that no session state is used; LiteLLM and Langfuse cannot, and keep a direct connection.
- Nothing was deployed when 022 was written; its production figures are configuration, not observations.
- Tempo, Loki and Grafana are one vendor's and link to each other; spans are kept seven days, like the logs.
- The trace id is also Langfuse's, which is why who may choose it is a security question.

## Not included

Pooling and profiling: see "Not done (disclosed)" in [tasks.md](tasks.md). Tracing:

- ~~The front door~~ Traced since 2026-12-01 (above); its unchecked routes (page, health, sign-in, webhooks) and the MCP routes are not.
- ~~Outbound HTTP, Postgres and Redis~~ Spans since 2026-12-01 (above). No `traceparent` is sent to any of them, and nothing is traced inside a server.
- The MCP gateway, the Telegram bot and scheduled jobs.
- Alerts on a failing exporter. Spans are best-effort and dropped, like metrics.
