# Quickstart: Validate the CLI and the Telegram Channel

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

> Tier 1 uses fakes for Telegram and for the authorization server (the second reproduces what was measured). Nobody has run the bot against the real Telegram (021-T060).

## Tier 1: hermetic

```bash
pytest -q tests/adapters/inbound/channels/cli tests/adapters/inbound/channels/telegram tests/adapters/inbound/channels/test_*.py
```

**Expected** (observed 2026-12-27): `394 passed`.

| Requirement | Evidence (under `tests/adapters/inbound/channels/`) |
|---|---|
| FR-001, 021-FR-011 no way around the door | `test_channels_use_the_door.py` |
| FR-002, FR-011, FR-012, FR-016 who is calling, refusals in words, header mode | `test_door.py`, `test_door_against_the_api.py` |
| FR-003, FR-013 the terminal's sign-in and Ctrl-C | `cli/test_auth.py`, `cli/test_chat.py` |
| FR-004 to FR-006 Telegram people | `telegram/test_people.py`, `test_oauth.py` |
| 021-FR-001 to 021-FR-004 approvals, stale pauses, `/cancel` | `telegram/test_approvals.py`, `telegram/test_bot.py` |
| 021-FR-005 replies that grow | `telegram/test_reply.py` |
| 021-FR-006 the inbox and the dispatcher | `telegram/test_inbox.py` |
| 021-FR-007 the webhook | `telegram/test_server.py` |
| 021-FR-008 linking | `telegram/test_link.py` |

FR-007, FR-009, FR-010 and FR-015 are the API's side; `tests/adapters/inbound/api/` holds them.

## Tier 2: the local stack, header mode

```bash
make up && make serve      # one terminal
make agent-worker          # another
make chat                  # a third; `make chat-hitl` asks before a write
```

## Tier 3: through the real door

1. `make front-door-up`, then `make chat` with `AUTH_MODE=identity`: a browser opens for the sign-in; the session is kept for the next run.
2. For Telegram: create a bot, set its token and `TELEGRAM_PERSON_SECRET`, add yourself with `make telegram-person TELEGRAM_ID=<id>`, and start the bot. Ask for something that writes and tap Approve.
3. Compare what you see with the acceptance lines of User Stories 021-1 to 021-5, and record it: T050, T051 and 021-T060 are open.

## Troubleshooting

| You see | It means |
|---|---|
| "Your sign-in can't be checked right now and nothing was sent" | the door or the authorization server does not answer |
| "You are not registered yet" | no person for that Telegram id; an operator adds one |
| the bot answers nothing in poll mode | a webhook is still set, or another process polls with the same token |
| the CLI says its port is in use | `CHANNEL_CLI_CALLBACK_PORT`; the port must be the registered one |
