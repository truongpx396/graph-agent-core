# Contract: Playbook Gates, the Claim Guard and the Board

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/agent/graph/playbook_gates.py`, `app/domains/ops/verdict.py`, `ToolDisplay.claims`. Reasoning: [`GRAPH_PATTERNS.md`](../../../docs/GRAPH_PATTERNS.md) 174 and 175,
[`CHANNEL_PATTERNS.md`](../../../docs/CHANNEL_PATTERNS.md) 176.

## Declaring a gate

A domain lists `PlaybookGate(playbook, tools, check)` in its manifest. `check` gets the calls that ran in this conversation and returns why the batch must not go on, or nothing.

## Over HTTP

`GET /chat/sessions/{thread_id}/steps` returns the playbook's steps; `GET /chat/sessions/{thread_id}/live` the turn a worker is running; `GET /v1/notices` the caller's notices. Shapes: [`openapi.json`](../../../openapi.json).

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | A gate can only refuse, and before a person sees the batch | `tests/agent/graph/test_playbook_gates.py` |
| 2 | A declined, refused or failed call does not count as run | `test_playbook_gates.py`, `tests/agent/runtime/test_playbook_progress.py` |
| 3 | A gate names a playbook that exists | `tests/domains/ops/test_verdict.py` |
| 4 | An answer that claims a write that never ran is sent back | `tests/agent/graph/test_claimed_unrun.py` |
| 5 | Steps and live turns are behind the transcript's own access rule | `tests/adapters/inbound/api/test_chat_session_live_and_steps.py` |
| 6 | A notice is seen only with a role in its domain | `tests/agent/runtime/test_notices.py` |
