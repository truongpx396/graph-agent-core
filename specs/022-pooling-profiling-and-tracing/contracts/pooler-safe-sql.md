# Contract: What a Pooled Connection Requires of the Code

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/platform/sql_store.py`. Tests: `tests/core/test_pooler_safe_sql.py`, `tests/core/test_pool_settings.py`, `tests/core/test_compose_pooler.py`,
`tests/integration/test_pgbouncer.py`.

## Opening a connection

Every pool and every direct connection of the app to `appdata` or `checkpointer` passes `POOLER_SAFE_CONNECTION_KWARGS`. The billing package repeats the value: it imports nothing from the app.

## Writing SQL

| Allowed | Not allowed | Why |
|---|---|---|
| `SET LOCAL`, `set_config(…, true)` | `SET`, `set_config(…, false)` | a session setting is inherited by the next tenant's transaction |
| `pg_advisory_xact_lock` | `pg_advisory_lock` | the same, for a lock |
| tables, CTEs | temporary tables that outlive the transaction, `LISTEN`, `PREPARE` | they live on the server connection |

`get_connection()` is one transaction: it commits on exit and rolls back on an error.

## What reaches Postgres directly

LiteLLM, Langfuse, the exporters, `postgres-init` and the migration scripts.

## Profiling

`start_profiling(service, domain=…)` is called once, at the start of a long-lived process, after telemetry is configured. It returns whether the profiler runs, and never raises.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | No app or billing SQL keeps state on a session | `test_pooler_safe_sql.py` |
| 2 | Every pool turns prepared statements off | `test_pool_settings.py`, and `test_pgbouncer.py` against a stricter pooler than production's |
| 3 | The sum of the caps fits Postgres | `test_compose_pooler.py` |
| 4 | Readiness goes through the pooler | `test_pgbouncer.py` |
| 5 | A profiler that cannot start does not stop the process, and is counted | `tests/platform/test_profiling.py` |
