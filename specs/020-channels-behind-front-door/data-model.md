# Data Model: The CLI and the Telegram Channel through the Front Door

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from `app/adapters/inbound/channels/`. **No relational table**: the state is one file on a terminal user's machine and keys in Redis.

## 1. People

| Entity | Identity | Made by |
|---|---|---|
| CLI user | the account they sign in to in a browser | the authorization server |
| Telegram person | `telegram-<Telegram id>` in one tenant | an operator (`make telegram-person`), or the bot when `TELEGRAM_AUTO_PROVISION` is on |
| Linked account | an existing account, tied to a Telegram id by `/login` | the person |

A Telegram person's password is `HMAC(TELEGRAM_PERSON_SECRET, tenant, id)`: 43 characters, derived each time, stored nowhere.

## 2. CLI session (a file)

Under the path in `CHANNEL_CLI_SESSION_FILE`, mode 600, written to a temporary name and renamed. It holds the sign-in's tokens and nothing else.

## 3. Fields of a chat request the channels use

| Field | Effect |
|---|---|
| `unattended` | an approval pause is declined, never approved |
| `require_approval` | the turn may pause |
| `replay_key` | 1 to 200 characters; a second request with the same key, conversation and person is the same turn |

A Telegram conversation is `telegram:<person>:<chat>`, and only that person may claim it.

## 4. Redis keys of the Telegram bot

| Key | Holds | Lifetime |
|---|---|---|
| `telegram:inbox:<domain>` | updates waiting, oldest taken first | until taken |
| `telegram:inbox:<domain>:processing` | updates in hand, with an attempt count | until handled |
| `telegram:approval:<domain>:<token>` | one shown approval: user, chat, conversation, text, message id, approval id | `TELEGRAM_APPROVAL_TTL_SECONDS` |
| `telegram:approval-claim:<domain>:<token>` | that somebody decided | 600 s |
| `telegram:approval-thread:<domain>:<conversation>` | the token waiting in that conversation | the same as the approval |
| `telegram:link:state:<state>` | a sealed one-time state: who asked, and the PKCE verifier | `TELEGRAM_LINK_STATE_TTL_SECONDS` |
| `telegram:link:confirm:<token>` | a sealed question waiting for the person's yes | 300 s |
| `telegram:link:user:<tenant>:<Telegram id>` | a sealed refresh token | until `/unlink`, or a refresh the authorization server refuses |

**States of an approval**: shown, claimed, then resumed; a claim whose resume the door refused is released; an expired one is cleared by the person's next message, never by a late tap.

**States of an update**: waiting, in hand, handled; one that has crashed the process three times is dropped and counted. At most 500 are held in memory and 50 for one chat.

## 5. Settings

| Setting | Default |
|---|---|
| `CHANNEL_API_URL`, `CHANNEL_CA_FILE` | the door's address; the CA that signed its certificate |
| `CHANNEL_CLI_CALLBACK_PORT`, `CHANNEL_CLI_TENANT`, `CHANNEL_CLI_SESSION_FILE` | `33420`; the tenant to sign in to; the session file |
| `TELEGRAM_PERSON_SECRET`, `TELEGRAM_TENANT`, `TELEGRAM_AUTO_PROVISION` | at least 32 characters; the bot's one tenant; `false` |
| `TELEGRAM_MODE`, `TELEGRAM_WEBHOOK_URL`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_LISTEN_HOST`, `TELEGRAM_LISTEN_PORT` | `poll`; the webhook needs the next two; loopback, `8081` |
| `TELEGRAM_MAX_CONCURRENT_CHATS` | `8` |
| `TELEGRAM_APPROVALS`, `TELEGRAM_APPROVAL_TTL_SECONDS` | `true`, `900` |
| `TELEGRAM_STREAM_REPLIES`, `TELEGRAM_STREAM_EDIT_INTERVAL_SECONDS` | `true`, `2.0` |
| `TELEGRAM_LINKING`, `TELEGRAM_LINK_PUBLIC_URL`, `TELEGRAM_LINK_KEY`, `TELEGRAM_LINK_STATE_TTL_SECONDS` | `false`; needed when on; a Fernet key; `600` |

## 6. Metrics

`channel_signin_total`, `channel_door_refusal_total{channel, reason}`, `channel_person_provisioned_total`, `channel_telegram_update_total`, `channel_telegram_approval_total`,
`channel_telegram_link_total`, `channel_telegram_webhook_total`.
