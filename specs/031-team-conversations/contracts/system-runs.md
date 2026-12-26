# Contract: Starting a System Run

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Shape: [`openapi.json`](../../../openapi.json). Tests: `tests/core/test_system_runs_rules.py`, `tests/agent/runtime/test_system_runs.py`, `tests/agent/runtime/test_system_run_expiry.py`,
`tests/adapters/inbound/api/test_system_run_route.py`, `tests/integration/test_system_run_real_stack.py`. Reasoning: [`ACCESS_PATTERNS.md`](../../../docs/ACCESS_PATTERNS.md) 143 to 145.

`POST /v1/system-runs`, with the domain in `X-Domain`, by an account whose token carries a role in `SYSTEM_RUN_ROLES`:

```json
{"playbook": "mail-incident-report", "ref": "<the source's own id>", "labels": ["urgent"], "autonomous": false}
```

| Answer | Meaning |
|---|---|
| 202 `{thread_id, request_id, started: true}` | one turn is queued |
| 202 `{thread_id, started: false}` | this event was started before; nothing is queued |
| 403 | the caller may not start runs here |
| 422 | not a skill of the domain, a reference or label outside its rule, or any other field |
| 429 | a cap is reached; send the event again later |

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | No text of the event's source is in the request or in the first message | `test_system_runs_rules.py`, `test_system_run_route.py` |
| 2 | A write pauses; it is never declined or approved by the run | `test_system_runs.py`, `test_system_run_real_stack.py` |
| 3 | The runner never answers, although it owns the conversation | `test_system_runs.py`, `test_system_run_real_stack.py` |
| 4 | One run for each event, and a failed publish gives the claim back | `test_system_runs.py` |
| 5 | An unanswered pause is cancelled, never approved | `test_system_run_expiry.py` |
| 6 | An event can only lower autonomy | `test_system_runs_rules.py` |
| 7 | Nobody can claim a `sysrun:` id through the chat route | `test_system_run_route.py` |
