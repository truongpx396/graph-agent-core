# Contract: An Autonomous Turn

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/agent/graph/autonomy.py`, `hitl.py`. Tests: `tests/agent/graph/test_autonomy.py`, `tests/integration/test_autonomy_real_postgres.py`. Reasoning:
[`GRAPH_PATTERNS.md`](../../../docs/GRAPH_PATTERNS.md) 134.

## Asking for it

`ChatRequest.autonomous: true` on one message. It does nothing with `unattended`, `require_approval` or `read_only`, or for a registered platform's user.

## Finding out where it does something

`GET /v1/runtime`: a tool with `auto_approve: true` runs unasked in such a turn here. A client offers the mode only where one does.

## What the stream says

`tool_start.auto_approved: true` on a call that ran without a person. A batch with one call that does not qualify is an ordinary `approval_required`, for the whole batch.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | An `outward` call always asks, and so does everything after it in the conversation | `test_autonomy.py` |
| 2 | The gate reads a checkpointed decision and never makes one | `test_autonomy.py`, `test_autonomy_real_postgres.py` |
| 3 | The mode does not carry to the next message | `test_autonomy.py` |
| 4 | A connected account's action is never automatic (specs/038) | `tests/agent/test_autonomous_never_connected_apps.py` |
| 5 | With no tool named by the operator, nothing changes | `test_autonomy.py` |

Listing another tool needs the reasoning of `spec.md`, "Which tools are listed", in the same change.
