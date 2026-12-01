# Feature Specification: Distributed tracing, with one id shared with Langfuse

**Feature Branch**: `feat/distributed-tracing`

**Created**: 2026-11-27

**Status**: Implemented. Verified hermetically and with the repository's collector and Tempo configs in throwaway containers (below); not run on the live stack or deployed.

**Input**: "I only see x-request-id, not a tracing id?" Then: build real tracing, and make sure it is not confused or mixed with Langfuse's trace id.

## Why

A turn crosses the HTTP API, a Redis stream, a worker, a graph of about a dozen nodes and several model and tool calls. Logs (RUNTIME_PATTERNS.md 112) answer *what happened to this request*; nothing answered *where its time went*. Langfuse records what the model saw, not the queue wait or the node timings, and gave its trace a random id that appeared in no log.

## Decisions

| Question | Decision | Why |
|---|---|---|
| How many "trace ids" | **One.** The W3C/OpenTelemetry id is what `trace_id` means in a log line, in `X-Trace-Id`, in Tempo and in Langfuse | Two ids with one name is the confusion to avoid; Langfuse accepts a caller's id and its v3 SDK uses the OpenTelemetry id itself |
| Several graph runs in one request (an unattended turn declining an approval) | One Langfuse trace; only the first run sends `name` and `input` | Langfuse upserts on id and keeps fields not sent (checked against the running v2 server) |
| A job run again after a crash | A new trace, with a link to the first | Two attempts must not be written into one record |
| An approval resume | A new request, so a new trace; `thread_id` joins them | It may come hours later |
| A client's `traceparent` | Never believed (~~the API always starts the trace~~: the front door may, below) | A caller who chose the id could write into another request's Langfuse trace |
| The LiteLLM proxy's own Langfuse traces | Left separate. The app never sends the proxy `trace_id` or `existing_trace_id` metadata | The proxy reads both (pinned image) and would merge its generations into the app's trace, counting every call twice |
| The tracer | Our own `TracerProvider`, not the global one | `mcp`, `langsmith` and `litellm` emit spans of their own whose contents we do not control |
| Instrumentation | By hand at the seams; ~~no auto-instrumentation~~ (changed 2026-12-01, below) | No new dependency, and no library records a URL, SQL text or Redis argument |
| Span content | Names, timings, token counts, ids, error CLASS. Never text, arguments, results, exception messages or the principal | Constitution V: metadata only |
| Backend | Tempo, single binary, 7 days (the logs' retention) | Same vendor as Loki and Grafana, which link the two |
| Sampling | `OTEL_TRACES_SAMPLE_RATIO`, 1.0, decided at the API and followed by the worker | A trace is exported whole or not at all |

## What a trace holds

`POST /chat/stream/queued` → `agent_job turn` (worker) → one `node <name>` per graph node → `chat <alias>` (token counts) and `execute_tool <name>`. An ingest upload continues into `ingest_job`. Under each of these, since the change below: the Postgres statements, Redis commands, HTTP calls and MinIO operations it made.

## Changed 2026-12-01: spans for the backing services

A reader of a trace could not see what a node's time was spent on. OpenTelemetry's own `psycopg`, `redis` and `httpx` instrumentations are now used, which reverses "no auto-instrumentation" above. Its reason still holds, so what they record is filtered rather than trusted.

| Question | Decision | Why |
|---|---|---|
| What the libraries record | One exporter wrapper rebuilds each of their spans from an allow-list; events and status messages are dropped, the error's class kept | A real run showed an exception's message (quoting a row's values) and a whole URL (a token in the path) |
| SQL text and Redis commands | Kept: placeholders (`%s`) and masked arguments (`SET ? ?`), cut at 1000 characters | The text is code; the values are not in it. SQL in this repository keeps values in parameters |
| A URL | Method and status; the path (never the query) and a service name only for a host the settings name, else `external` | A page a person asked for is as private as its words |
| The trace context on outbound calls | Taken off again unless the destination reads it (nobody, yet) | An outside site has no use for it |
| Volume | No client span without a span above it; none for the per-token publish, the cancel check or the results poll | An answer of 500 tokens would be 500 Redis spans |
| The provider | Still ours, given to each instrumentation | The decision about `mcp`, `langsmith` and `litellm` is unchanged |
| The libraries' metrics | Off | A series would be labelled with whatever host was called |

## Changed 2026-12-01: the front door and the ML service

| Question | Decision | Why |
|---|---|---|
| Where a trace starts | At Caddy, for the checked routes; at the API otherwise | The check and the proxying were invisible |
| Which context the API believes | Only one sent with an identity the door signed, in identity mode | The old rule's reason stands: the trace id is Langfuse's too. Only the door can sign, and only the API receives the signature |
| A context the client sent | Removed on every site, before anything reads it | Measured: Caddy continues what it is given |
| authlimit | A span per decision (route class, outcome, reason, status) and one around the bucket call, written by hand | Its Redis keys name the tenant and the person, so no command is recorded |
| authlimit and the ML service | Follow a sampled parent, never start a trace | A probe or scrape would be a trace every few seconds |
| The ML service | A span per request: route, status, model, number of items | Timing seen from inside; never a text |
| Who is sent `traceparent` by the app | The ML service only | The one thing outside the app that reads it |
| Sampling | Caddy's, from the same `OTEL_TRACES_SAMPLE_RATIO` | A trace is whole or absent |
| The caller's address and browser | Deleted by the collector | Caddy's defaults record them; a trace holds names and timings |

## Success criteria

- One request's spans share one trace id across the API and worker, and every log line of it carries that id (`tests/core/test_distributed_tracing.py`).
- No question, argument, answer or principal appears in any span (same test).
- A real Postgres and Redis: pooled statements, the checkpointer's writes and an async pipeline are spans, with no value in them (`tests/integration/test_client_spans.py`).
- The shipped Caddy image with the shared routing passes on no client's trace context and gives the check and the API the same new one (`tests/integration/test_gateway_trace_context.py`).
- Run once by hand, 2026-12-01, in throwaway containers (the real routing, a built authlimit, the API in identity mode, the repository's collector config): one trace of 12 spans in `caddy-gateway`, `authlimit` and `agent-core-api`; a forged id was not used.
- With the repository's `otel-collector` and `tempo` configs, a turn exported over OTLP is one tree of 17 spans in two services, opens in the provisioned Grafana datasource and offers its logs.

## Not included

- ~~The front door~~ Traced since 2026-12-01 (above); its unchecked routes (page, health, sign-in, webhooks) and the MCP routes are not.
- ~~Outbound HTTP, Postgres and Redis~~ Spans since 2026-12-01 (above). No `traceparent` is sent to any of them, and nothing is traced inside a server.
- The MCP gateway, the Telegram bot and scheduled jobs.
- Alerts on a failing exporter. Spans are best-effort and dropped, like metrics.
