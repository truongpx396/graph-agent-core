# Contract: The Event Sequence a Client Reads

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. The shapes are in [`openapi.json`](../../../openapi.json); how to write a client is [`INTEGRATION.md`](../../../docs/INTEGRATION.md). This file is what holds between events.
Tests: `tests/contract/test_recordings.py`, `tests/contract/test_integration_guide.py`; the recordings are in `tests/contract/recordings/`.

## Order

1. `status: queued`, always first.
2. `status: started`, before anything runs. Again if a dead worker's job is taken over, followed by `retry` when an answer is written afresh.
3. Tokens, tool events and notes. A `tool_end` is paired with its `tool_start` by `call_id`.
4. `usage`, then exactly one ending: `done`, `approval_required` or `error`.

If no worker's event arrives within the first-response deadline, the stream ends with `worker_unreachable`. A reader that reconnects sends `Last-Event-ID`.

## What a client must do

- Ignore an event `type` or an error `code` it does not know.
- On `retry`, drop the text shown so far for this answer.
- Send the `approval_id` it showed with the decision. An answer with a stale id is `approval_superseded` and runs nothing.
- Show an unknown cost as unknown.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | The recorded sequences | `test_recordings.py` (re-record only on purpose: `make contract-record`) |
| 2 | The guide's adapter works as printed | `test_integration_guide.py` |
| 3 | An event type or error code is added only with a major version | `make openapi-breaking`, `make openapi-version` |
| 4 | A decision applies to the pause it names and to no other | `tests/agent/graph/test_approval_binding.py` |
| 5 | A request flag only restricts | the API's tests |
