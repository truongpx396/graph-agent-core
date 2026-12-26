# Contract: Whose Trace Context is Believed, and What a Span May Hold

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/core/spans.py`, `app/platform/client_spans.py`, `deploy/shared/caddy/gateway.caddyfile`. Tests: `tests/core/test_distributed_tracing.py`,
`tests/platform/test_client_spans.py`, `tests/integration/test_gateway_trace_context.py`. Reasoning: [`RUNTIME_PATTERNS.md`](../../../docs/RUNTIME_PATTERNS.md) 113.

## Incoming context

| Arrives at | From | Used? |
|---|---|---|
| Caddy | anyone | never: `traceparent`, `tracestate` and `baggage` are removed on every site |
| the API | a request with an identity the door signed, identity mode | yes |
| the API | anything else | no: the API starts the trace |
| a worker | the job's `trace_context` | as a parent; as a link when the job runs again |
| authlimit, the ML service | a sampled parent | yes; neither starts a trace |

## Outgoing context

Sent to the ML service. Taken off every other request before it leaves.

## Adding a span

Names, counts, ids and an error's class. For a call made once per token or per poll, wrap the one awaited call in `spans.quiet()`. An attribute a library adds is dropped until it is listed in
`client_spans.py`.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | One id across processes, log lines and the response | `test_distributed_tracing.py` |
| 2 | No question, argument, answer or principal in any span | `test_distributed_tracing.py` |
| 3 | A client cannot choose a trace id | `test_gateway_trace_context.py`, `test_distributed_tracing.py` |
| 4 | An unlisted library attribute, an event or a status message is not exported | `test_client_spans.py` |
