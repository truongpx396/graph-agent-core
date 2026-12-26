# Research: Connection Pooling, Profiling and Distributed Tracing

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

## Part 1: pooling and profiling (022)

All runs on 2026-11-04, Docker 29.5.2 on arm64, in an isolated network beside the maintainer's own stack (nothing of theirs touched).

### Run (measured)
- **psycopg 3.3.4 (`psycopg/_preparing.py`)**: `prepare_threshold=None` disables prepared statements; `0` prepares on the first execution (`count >= threshold`); the default is 5. The checkpointer's `prepare_threshold: 0` is the *opposite* of pooler-safe. An earlier answer in this conversation called it pooler-friendly; that was wrong, found by reading the source.
- **edoburu/pgbouncer v1.26.1-p0** (PgBouncer 1.26.1), `pool_mode=transaction`, `max_prepared_statements=0`, `default_pool_size=5`: runs read-only, `--cap-drop ALL`, `no-new-privileges`, as uid 70, with one tmpfs on `/etc/pgbouncer` (its entrypoint writes `pgbouncer.ini` and `userlist.txt` there). Scram auth works from `DATABASE_URLS`.
- **Behind it**, 60 runs of one statement over a 3-connection pool: `prepare_threshold=0` -> 8 distinct errors (`DuplicatePreparedStatement`, `InvalidSqlStatementName`); default -> none (a single client reuses one server connection); `None` -> none. A heavier load (12 pools x 40 transactions with `pg_sleep`): default -> ~70 of 480 fail, `None` -> 0 of 480, three attempts each. So the default is not safe, and a light test would not have shown it.
- **Multiplexing**: 150 concurrent transactions from 15 pools of up to 10 client connections finished on at most 5 server connections.
- **prometheuscommunity/pgbouncer-exporter v0.12.1** runs hardened (user `nobody`); metrics used: `pgbouncer_up`, `pgbouncer_pools_client_waiting_connections`, `pgbouncer_pools_client_maxwait_seconds`.
- **pyroscope-io 1.3.0 / 1.4.0 (cp313 manylinux wheels)**: from a container with `cap_drop: ALL`, read-only root, uid 1000, `no-new-privileges`, profiles reach the server and the flame graph contains the function that burned the CPU. `configure()` returns in ~13 ms. An unresolvable host or a refused port: exit 0, no startup or shutdown delay, errors only in the native log. **A server that is not ready drops pushes silently** (my first two runs showed nothing for this reason).
- **grafana/pyroscope 2.3.5**: the default (`v1-v2-dual` storage, segment-writer write path) took ~3 minutes to report ready and 97 MiB idle; `-architecture.storage=v1 -write-path=ingester` (the v1 behaviour, documented in the 2.0 release notes) took 19 s and 38 MiB, and accepts the SDK's pushes.

### Not verified (disclosed)
- Nothing ran on the production droplet or across the VPC; the firewall rule and the app-to-observability address are untested (`terraform validate` only).
- The Grafana datasource was provisioned but the Explore / flame-graph panel was not opened in a browser.
- Pyroscope's overhead on the app was not measured under load (the SDK samples at 100 Hz by default; `PYROSCOPE_SAMPLE_RATE` lowers it).
- `-write-path=ingester` is a transitional mode of a 2.x server; the default mode is not what was chosen (cost above) and a later 2.x may remove the flag.
- Compose image digests are not tracked by Dependabot (it reads `/` and `/docker`); they are bumped by hand like LiteLLM's.

## Part 2: distributed tracing (024)

The three tables are the spec's own decisions, moved here unchanged on 2026-12-27. Each names what it replaced where it reversed an earlier one.

### Decisions (2026-11-27)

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

### Changed 2026-12-01: spans for the backing services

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

### Changed 2026-12-01: the front door and the ML service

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

### What was measured

From the PRs' descriptions.

| Question | Answer | Source |
|---|---|---|
| What do the libraries record as shipped? | an exception's message with a row's values; a whole URL with a token in the path; a `traceparent` on every outbound request, outside sites included | #342 |
| Does Caddy start a trace or continue one? | it continues whatever id a client sends, so the headers are removed on every site; with the removal taken out, all nine cases of the test fail | #343 |
| Does Langfuse accept a second write with the same id? | yes: it keeps the fields that are not sent (checked against the running v2 server) | #308 |
| Does the model gateway read trace ids? | the pinned image reads `trace_id` and `existing_trace_id` | #308 |
