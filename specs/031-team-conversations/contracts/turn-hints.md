# Contract: The Turn Hint Stream

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: the text of the 035 spec, with the invariants added on 2026-12-27. Tests: `tests/core/test_hint_audience.py`, `tests/agent/runtime/test_hints.py`, `tests/adapters/inbound/workers/test_turn_hints_from_worker.py`,
`tests/adapters/outbound/redis/test_hints_bus.py`, `tests/adapters/inbound/api/test_chat_events.py`, `tests/integration/test_hint_bus_real_redis.py`.

## What it is

`GET /chat/events` (a `read` at the front door, contract 4.18.0). `data: <json>` frames, each with a `type`, as every stream here (`app/adapters/inbound/api/events.py`):

| Frame | When | What the page does |
|---|---|---|
| `hello` | the stream is listening; carries `max_age_seconds` and `keepalive_seconds` | refetch what it shows (the gap before this is unknown) |
| `hint` `started` | a worker began a turn, resume or summary in a conversation the person may read; its events can be read now | ask `GET /chat/sessions/{id}/live`, and follow the turn |
| `hint` `settled` | it ended or paused | refetch the lists (conversations, approvals) |
| `hint` `resync` | this reader fell behind, or the server's connection to Redis dropped and came back | refetch everything shown |
| `bye` | `age`, `drain` or `unavailable` | reconnect after a wait with jitter; not an error |

`: keepalive` comments while it is silent. 404 while the deployment has `HINTS_ENABLED` off (the page polls instead), 429 past `HINTS_MAX_PER_PERSON`, 503 while the API is stopping.

## Who hears what (Constitution Principle I)

A hint about a conversation must reach a person exactly when they may read it. Checking every reader on every event is one lookup per reader per hint, so the rule is split in two and the halves meet in a channel name (`app/core/hint_audience.py`, pure, like `session_access.py`):

- **Publish to** the conversation's owner's channel, and to its domain's channel when `AccessRules.opens(domain, conversation_shared)`.
- **Listen on** your own channel, and on the channel of each domain where `may_share(domain)` and your verified roles give you a standing there.

`tests/core/test_hint_audience.py` runs both halves and `session_access.decide(READ)` over every combination of six rule sets, three domains, shared or not, two owners, two tenants and seven role sets (1,008), and requires the same answer. Weakening either half fails it (checked by hand). A channel is a digest of `["person"|"domain", tenant, id]`: an id containing a separator cannot name another's channel, and no tenant or person id is written to Redis. The owner and "is it the team's" come from the conversation's row, never from the job's ctx (a teammate's turn is sent with the teammate's). A hint carries no title, message, tool or argument.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | The two halves of the audience rule equal `decide(READ)` | `test_hint_audience.py` |
| 2 | A hint shows nothing by itself; the page fetches as itself | `test_chat_events.py` |
| 3 | `started` follows the event a page will read | `test_turn_hints_from_worker.py` |
| 4 | A failing bus never fails a turn | `test_hints.py`, `test_turn_hints_from_worker.py` |
| 5 | Everything a stream took is given back, however it ends | `test_chat_events.py` |
