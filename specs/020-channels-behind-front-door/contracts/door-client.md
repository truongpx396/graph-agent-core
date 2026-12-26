# Contract: A Channel is a Client of the Front Door

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/adapters/inbound/channels/door.py`, `oauth.py`, `cli/auth.py`. Tests: `tests/adapters/inbound/channels/test_door.py`, `test_door_against_the_api.py`,
`test_channels_use_the_door.py`, `test_oauth.py`.

## What a channel may do

Call `POST /chat/stream/queued`, `/chat/resume` and `/chat/cancel` at `CHANNEL_API_URL`. Nothing else: not the queue, the result streams, the cancel flags or the graph.

## Who it says it is

| API mode | What is sent |
|---|---|
| `identity` (default) | a bearer token the door verifies; never a tenant or a person |
| `headers` (development) | `X-Tenant-Id` and `X-Principal-Id`, unproven |

The mode is chosen by configuration, never guessed from an answer.

## What it gets back

The API's own events: `token`, `tool_start`, `tool_end`, `citations`, `followups`, `approval_required`, `error`, `done`. Every refusal becomes one `error` event in words:

| Answer | Reason counted | What the person is told |
|---|---|---|
| 401 | `unauthenticated` | their sign-in was refused (after one silent renewal) |
| 403 | `forbidden` | they may not do that |
| 404 | `not_found` | the conversation was not found |
| 429 | `rate_limited` | how many seconds to wait |
| 502, 503, 504, no connection | `unavailable` | nothing was sent |
| 422 | `invalid` | the request was refused |

A connection lost after the first event says the request may still be running; it never claims that nothing was sent.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | A channel cannot reach the queue or the graph | `test_channels_use_the_door.py` |
| 2 | No other route is tried when the door does not answer | `test_door.py` |
| 3 | `unattended` can only decline | the API's tests, and `telegram/test_bot.py` |
| 4 | A replay key never reaches another person's turn | `test_door_against_the_api.py` and the API's tests |
| 5 | No token, key or password in a log, a label or an error | `cli/test_auth.py`, `telegram/test_api.py` |
