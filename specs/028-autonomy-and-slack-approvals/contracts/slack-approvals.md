# Contract: The Slack Approvals Bot

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/adapters/inbound/channels/slack/`. Tests: `tests/adapters/inbound/channels/slack/`. Reasoning: [`CHANNEL_PATTERNS.md`](../../../docs/CHANNEL_PATTERNS.md) 139. It is also a client
of the front door, so [specs/020's contract](../../020-channels-behind-front-door/contracts/door-client.md) holds here.

## Listener

| Route | Authenticated by |
|---|---|
| `POST /slack/commands`, `POST /slack/interactivity` | Slack's `v0` signature over the raw body, compared in constant time; at most five minutes old and 500,000 bytes; the configured workspace |
| `GET /slack/link/callback` | a one-time state |
| `POST /slack/link/confirm` | the page's one-time token |

A signed request is acknowledged at once and worked on afterwards; a failure then is counted and logged.

## Commands

`/agent login`, `/agent logout`, `/agent approvals` (at most five at once, with a count of the rest).

## A click

| Click | Result |
|---|---|
| the first, in time, by the user it was shown to, still linked to the same account | one `POST /chat/resume` with the pause's `approval_id` |
| anyone else's, a second, another workspace's | nothing; the API is not called |
| after it expired | it says so; the pause stays and can be answered in the chat |
| the door refuses | the claim is released and the buttons come back |

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | Only a click by the owner approves | `test_approvals.py`, `test_bot.py` |
| 2 | Nothing is read from an unsigned request | `test_signature.py`, `test_server.py` |
| 3 | A hint shows and decides nothing | `tests/agent/runtime/test_approval_hints.py`, `test_bot.py` |
| 4 | A link needs a yes on a page that names both sides, and is sealed at rest | `test_link.py` |
| 5 | What a model wrote cannot ping or link | `test_api.py`, `test_bot.py` |
