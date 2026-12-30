# connected-apps

A person connects their own accounts (Gmail, Google Drive, Sheets, Docs and Calendar, Notion, Slack, a Slack bot, a Telegram bot,
a Facebook Page) and an agent acts through them, every write after a person approves it. This package is the part that does
not depend on any one agent: the catalog of apps and their tools, the sealed credentials and the table they live in, the connect flows, the token refresh
and the provider calls. Each app is added by its own pull request; the five Google apps (Gmail, Calendar, Drive, Sheets, Docs), Notion, Slack, the Slack bot, Telegram and a Facebook Page are built; X is to come.

It imports nothing from the application that hosts it, so another project can install it as it is. `tests/test_boundary.py`
fails the build on any import the package's own `pyproject.toml` does not declare.

Its spec, plan and tasks are in [`specs/038-connected-apps/`](specs/038-connected-apps/).

## What is here so far

The foundation (delivery PR 1), the reading half of the HTTP contract (PR 2), connecting an account (PR 3): the OAuth flow bound to the browser that started it, and a pasted secret checked before it is kept, and acting through an account (PR 4): the account chosen by code, the credential refreshed once per connection, a call's result scrubbed then cut, and connecting on demand from the conversation (PR 5: the two refusals that need a connection reach the client as `tool_end.connect`, a card), and the account a person approved is the one a call runs on, whoever approved it (PR 6). Gmail and Google Calendar are the first real apps (PR 7): eleven tools over one Google OAuth client. Every app here has been run against the real provider once; what worked and what is still open is [quickstart section 4](specs/038-connected-apps/quickstart.md#4-live-check-per-app). An account can be renamed, chosen, reconnected and disconnected (PR 8), and connected for the whole team by the people the host names (PR 9). Google Drive, Sheets and Docs (PR 10) add twelve tools over the same client. Notion (PR 11) adds five. Slack, as the person and as the team's bot (PR 12), adds six. Telegram (PR 13) adds three, and is the first app connected by a pasted secret. A Facebook Page (PR 15) adds three, and picking one account when a sign-in gave several; run once against the real Facebook, on one Page.

| Module | What it is |
|---|---|
| `settings.py` | `ConnectedAppsSettings`: which apps a deployment offers, the sealing keys, the public URL, each provider's OAuth client |
| `host.py` | What a host hands the package once at start-up (`configure`), and `Identity` |
| `catalog/` | The types an app and its tools are described with, the registry and the rules every catalog entry must follow; one file per app, `fields.py`, the argument types and card lines they share, and `googlefiles.py`, a Google file named by its id or its link. `steps.py` is what a call's row says while the agent works: the app, what the call is about and what came back. A new tool gets a line there |
| `vault.py` | Seals and opens a credential with the newest of the deployment's keys; an older key still opens what it sealed |
| `store.py` | The only SQL the package runs: tenant in every statement, the owner in every read of a personal connection |
| `http.py` | What a host's routes answer, as plain functions over an `Identity`: the catalog with tab and category counts, an app's page (accounts and tools), its logo |
| `assets/logos/` | One SVG per app, added with its provider; an app without one gets a lettermark |
| `flows.py` | Connecting: the OAuth start and callback (PKCE, a `ca_flow` cookie whose hash the flow keeps, single use), the choice when one sign-in gave several accounts, and the pasted secret |
| `manage.py` | Changing an account that is connected: rename, choose, disconnect (withdrawn at the provider first, unless another app here uses the same sign-in), each answering "no such account" for one that is not the caller's to change |
| `providers/` | `oauth.py`, each provider's endpoints, the code exchange, refresh and revoke; `api.py`, one call to a provider and what each way it can fail means; `notion.py`; `slack.py`, both Slack apps; `telegram.py`; `facebook.py`; `facebook_media.py`, which carries pictures or a video from Google Drive to a Page; the registries a provider fills (`IDENTIFY`, `CHECK_SECRET`, `TOOL_RUNNERS`, and `CARRYING_RUNNERS` for a tool that reads from a second app). `google/`: who connected (`account.py`), what Google means by "slow down" (`api.py`), and what runs the tools (`gmail.py`, `calendar.py`, `drive.py`, `sheets.py`, `docs.py`), with `mcp.py` (one call to a Google MCP server) and one `*_mcp.py` for each app (its tools over that), and `mailtext.py` (an email's text) and `files.py` (a file made once) |
| `accounts.py` | Which account a call uses (`choose`): the person's own *in use*, else the team's, else none; a system run sees the team's only. `recorded`: the account an approval named, while it is still in use |
| `tokens.py` | The credential a call uses: the access token while fresh (one with no expiry until the provider refuses it, then renewed once), else one refresh per connection (an `asyncio.Lock` and a Postgres advisory lock), a rotated refresh token stored, a refused refresh marked `needs_reconnect` |
| `runner.py` | One tool call: the account the approval named, or `account_changed`, the scope, the credential, the provider's runner (`TOOL_RUNNERS`), then scrub and bound. `call_key` names the call to the provider, so a second delivery is recognised there |
| `refusals.py` | Why a call did not run, as a kind and fixed words that never carry a provider's body |
| `scrub.py` | Token shapes removed from every log record, error and result; `get_logger` for a module |
| `migrate.py` | Applies `sql/` to a database, for a host that has no init scripts of its own |
| `metrics.py` | Counters on the OpenTelemetry API |
| `sql/001-connections.sql` | `ca_connections` and `ca_connection_events` |

## Slack here, and a host's own Slack

Both Slack apps are accounts that somebody connects on the Apps page, and that person or the team can take back there. A host may have Slack of its own beside them. In this repository
that is the connectors of specs/029 (an incoming webhook that a tenant's critical notices go to) and the approvals bot of specs/030 (a bot token the operator sets, which carries a
paused action to the person who owns it). Neither reads or posts for the agent, and neither is used here. Register a **separate Slack app** for `SLACK_OAUTH_CLIENT_ID`: a workspace
has one bot token per Slack app, so disconnecting the Slack bot here would switch off an approvals bot that shares its app.

## What a host provides

```python
import connected_apps

connected_apps.configure(
    source=...,    # an object whose connection() is an async context manager over a psycopg AsyncConnection: one block, one transaction
    flows=...,     # put(key, value, ttl_seconds) and take(key) (get and delete, atomically): Redis SET EX and GETDEL
    settings=None, # ConnectedAppsSettings(); read from the environment when left out
)
```

Until it is configured every entry point raises `ConnectionsNotConfiguredError`: the package never guesses a database.

The schema is `sql/001-connections.sql`. A host with its own init scripts copies it (this repository keeps a byte-equal copy as
`postgres-init/50-connected-apps.sql`, held equal by a test); any other host runs `python -m connected_apps.migrate` with
`CONNECTED_APPS_DATABASE_URL` set. The script can be applied any number of times.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `CONNECTED_APPS_ENABLED` | empty | comma-separated app ids this deployment offers; empty offers none |
| `CONNECTED_APPS_KEYS` | empty | Fernet keys, newest first; empty means no app can be connected |
| `CONNECTED_APPS_PUBLIC_URL` | empty | the public base a provider redirects back to (`<it>/v1/apps/oauth/callback`) |
| `CONNECTED_APPS_FLOW_TTL_SECONDS` | 600 | how long a started connect may wait for its callback |
| `CONNECTED_APPS_TIMEOUT_SECONDS` | 20 | per provider call |
| `CONNECTED_APPS_RESULT_MAX_CHARS` | 12000 | a tool result is cut to this after scrubbing |
| `CONNECTED_APPS_GOOGLE_MCP` | empty | the Google apps that call Google's MCP servers, not its REST APIs (any of `gmail`, `googlecalendar`, `googledrive`, `googlesheets`, `googledocs`; which of their tools move is in research R16); what to set up first is in quickstart section 1 |
| `GOOGLE_OAUTH_CLIENT_ID`/`_SECRET`, `NOTION_…`, `SLACK_…`, `X_…`, `FACEBOOK_APP_ID`/`_SECRET` | empty | each provider's OAuth client |

Make a key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. To rotate, put the new
key first and keep the old one after it until every row is resealed (a row records the id of the key that sealed it).

## Tests

```bash
cd packages/connections && pytest -q     # hermetic, needs nothing running
```

The host's own tests hold the other side of the boundary (`tests/connections/` in this repository) and run the store against a
real Postgres (`tests/integration/test_connected_apps_store.py`).
