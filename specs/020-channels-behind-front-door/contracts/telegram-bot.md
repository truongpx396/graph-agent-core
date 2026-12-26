# Contract: The Telegram Bot's Approvals, Webhook and Account Linking

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/adapters/inbound/channels/telegram/`. Tests: `tests/adapters/inbound/channels/telegram/`. Reasoning: [`CHANNEL_PATTERNS.md`](../../../docs/CHANNEL_PATTERNS.md) 92 to 94.

## Buttons

`callback_data` is `ap:<token>:y` or `ap:<token>:n`: a random token, never what is being approved. Telegram allows 64 bytes.

| Tap | Result |
|---|---|
| by the person it was shown to, first | the pause is resumed once, with their decision |
| by anyone else | answered, does nothing, still open for its owner |
| a second tap, or a redelivered one | does nothing |
| after it expired | says so; cancels nothing |
| the door refuses the resume | the claim is released and the buttons come back |

## Commands

`/start`, `/help`, `/cancel` (never waits behind the turn it stops), `/login` and `/unlink` (private chats, when linking is on).

## Listener

| Route | Authenticated by | Answers |
|---|---|---|
| `POST /telegram/webhook` | `X-Telegram-Bot-Api-Secret-Token`, compared in constant time | 200 only after the update is in Redis; 503 when it cannot be; a refusal queues nothing |
| `GET /telegram/link/callback` | a one-time state, bound to the Telegram id that asked | a page that names both accounts and asks; binds nothing |
| `POST /telegram/link/confirm` | the page's one-time token | saves the link |

These routes are not behind the front door's token: neither Telegram nor a returning browser carries one. The door charges them to the caller's address.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | Only the owner's tap, once, approves; no timeout does | `test_approvals.py`, `test_bot.py` |
| 2 | An update is acknowledged after it is stored, not after it is answered | `test_inbox.py`, `test_server.py` |
| 3 | One chat's updates run in order; chats run in parallel | `test_inbox.py` |
| 4 | A state or a confirmation works once | `test_link.py` |
| 5 | An account of another tenant is refused; the tenant comes from the token | `test_link.py` |
| 6 | What is stored for a link is sealed | `test_link.py` |
