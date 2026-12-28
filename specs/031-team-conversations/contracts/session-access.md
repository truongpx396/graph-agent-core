# Contract: Who May Do What to a Conversation

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/core/session_access.py`, called through `app/agent/runtime/sessions.py`. Tests: `tests/core/test_session_access.py`, `tests/agent/runtime/test_shared_sessions.py`,
`tests/adapters/inbound/api/test_shared_session_routes.py`, `tests/integration/test_shared_sessions_real_postgres.py`. Reasoning: [`ACCESS_PATTERNS.md`](../../../docs/ACCESS_PATTERNS.md) 140 to 142.

The table of actions and callers is in the [spec](../spec.md#the-rule).

## Over HTTP

| Request | What it adds |
|---|---|
| `GET /chat/sessions?shared=true` (and `domain`) | the team's conversations the caller may open, each with `can_send` and `can_approve` |
| `GET /chat/approvals?shared=true` | the team's pauses, for an approver only |
| any route on a conversation | asks `authorize` for the action it means; a refusal is the 404 of an unknown one |

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | One pure function decides; nothing re-derives it | `test_session_access.py`, `test_shared_session_routes.py` |
| 2 | Roles come only from the verified token | `tests/adapters/inbound/api/`, authlimit's own tests |
| 3 | Unset, half-set and unknown are refusals | `test_session_access.py` |
| 4 | A refused call queues, marks and logs nothing as an answer | `test_shared_session_routes.py` |
| 5 | Only the owner deletes; a reader never answers | `test_session_access.py` |
| 6 | A tenant boundary is never crossed | `test_session_access.py`, `test_shared_sessions_real_postgres.py` |
