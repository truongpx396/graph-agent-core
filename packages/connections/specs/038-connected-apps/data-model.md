# Data model: connected apps (038)

Phase 1 output of [plan.md](plan.md), from the entities in [spec.md](spec.md#key-entities).

Three kinds of thing: what is **defined in code** (the catalog), what is **stored** (connections and their audit), and what **waits briefly** (a connect flow). Then the types at the two seams: what the package asks of its host, and what the agent's tools see through the port.

## Defined in code: the catalog (`connected_apps.catalog`)

```python
Tier = Literal["read_only", "mutating", "outward"]
Scope = Literal["personal", "team"]

@dataclass(frozen=True)
class OAuth2Method:
    provider: Literal["google", "notion", "slack", "x", "facebook"]   # one token endpoint, one revoke endpoint per provider
    scopes: tuple[str, ...]           # what THIS app asks for; Google apps share a client, not a scope list
    extra_authorize_params: Mapping[str, str] = {}   # e.g. access_type=offline, include_granted_scopes=true
    user_scopes: bool = False         # Slack: user token (the person) instead of bot token

@dataclass(frozen=True)
class SecretMethod:
    field_label: str                  # "Bot token"
    help: str                         # where to get one, shown in the dialog
    # the package's provider module checks the secret and returns the account's id and display name

@dataclass(frozen=True)
class ToolDefinition:
    tool_id: str                      # GMAIL_SEND_EMAIL: ^[A-Z][A-Z0-9_]{2,63}$, prefixed with the app's prefix
    title: str                        # "Send an email"
    description: str                  # written for a person AND the model; reviewed like a prompt (make prompt-check)
    tier: Tier
    args: type[pydantic.BaseModel]    # bounded strings, closed enums, no free-form dicts
    needs_scopes: frozenset[str]      # a connection without them gets `missing_scope`
    describe: Callable[[Mapping[str, object], str], str]   # (raw args, account display name) -> the approval card's sentence
    idempotency: Literal["target_key", "natural", "first_layer_only"]   # research.md R8, shown in the docs table and tested

@dataclass(frozen=True)
class AppDefinition:
    id: str                           # gmail, googledrive, googlesheets, googledocs, googlecalendar, notion, slack, slackbot, telegram, x, facebook
    name: str
    category: str                     # one of CATEGORIES (Communication, Productivity, Content & Files, Social, ...)
    description: str
    logo: str                         # file name under connected_apps/assets/logos/
    tool_prefix: str                  # GMAIL_: every one of its Tool IDs starts with it
    method: OAuth2Method | SecretMethod
    scopes_allowed: frozenset[Scope]  # slackbot: {"team"}; slack, x: {"personal"}; the rest: both
    tools: tuple[ToolDefinition, ...]
```

A test holds the catalog to its rules: unique ids, every Tool ID prefixed with its app's prefix, every write has `describe` and an `idempotency`, every string field of every args model has a `max_length`, no field is `dict` or `Any`, every scope a tool needs is one its app asks for.

## Stored: Postgres

The package owns its schema in `packages/connections/src/connected_apps/sql/` (numbered, re-runnable), applied by `connected_apps.migrate` the way `credit_billing.migrate` is. The agent app keeps a copy as `postgres-init/50-connected-apps.sql` for a fresh volume, held equal to the package's by a test (as `tests/core/test_billing_package_copies.py` does), and lists it in `deploy/shared/appdata-migrate.sh`.

### `ca_connections`

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | made by code (`uuid4`; a connection is not a tool write) |
| `tenant` | `text NOT NULL` | Principle I: every statement filters on it |
| `app` | `text NOT NULL` | a catalog id; a row for an app no longer in the catalog is listed as *Unavailable* |
| `scope` | `text NOT NULL CHECK (scope IN ('personal','team'))` | |
| `owner` | `text NULL` | the person's principal; `CHECK ((scope = 'personal') = (owner IS NOT NULL))` |
| `provider_account_id` | `text NOT NULL` | Google `sub`, Notion bot id, Slack workspace and user, or the workspace for its bot, Telegram bot id, X user id, `<who signed in>/<the Page>` on Facebook. What is before a `/` is the sign-in, which two accounts can share |
| `display_name` | `text NOT NULL` | the provider's name for the account (an email, a workspace, `@bot`), at most 200 characters |
| `label` | `text NULL` | the person's rename, 1 to 60 characters |
| `granted_scopes` | `text[] NOT NULL` | what the provider actually granted |
| `status` | `text NOT NULL CHECK (status IN ('active','needs_reconnect'))` | |
| `in_use` | `boolean NOT NULL DEFAULT false` | at most one per (tenant, app, scope, owner): partial unique index |
| `sealed_secret` | `bytea NOT NULL` | refresh token, long-lived token or pasted secret, sealed (research.md R6) |
| `secret_key_id` | `text NOT NULL` | which key sealed it |
| `sealed_access_token` | `bytea NULL` | the current access token, sealed, when the provider has a short-lived one |
| `access_expires_at` | `timestamptz NULL` | |
| `created_by` | `text NOT NULL` | |
| `created_at`, `updated_at` | `timestamptz NOT NULL DEFAULT now()` | |
| `last_used_at` | `timestamptz NULL` | set by a tool call, at most once a minute per connection |

Indexes:
- `UNIQUE (tenant, app, scope, COALESCE(owner, ''), provider_account_id)`: the same account connected again updates its row (FR-014).
- `UNIQUE (tenant, app, scope, COALESCE(owner, '')) WHERE in_use`: one *in use* per person per app, one per team per app.
- `(tenant, owner)` for the Connected tab.

### A connection's states

```text
            connect (OAuth callback or checked secret)
   (none) ───────────────────────────────────────────▶ active
                                                        │  ▲
          refresh refused, or no key opens the secret   │  │ reconnect (same row, new credentials)
                                                        ▼  │
                                                   needs_reconnect
   active / needs_reconnect ── disconnect ──▶ (row deleted; a `disconnected` event stays)
```

`in_use` is independent of status: choosing another connection clears it on the old one in the same transaction. A connection that is `needs_reconnect` and `in_use` is still the one a call chooses, so the call says `needs_reconnect` rather than quietly falling back to the team's account.

### `ca_connection_events`

An audit trail; never holds a secret or a provider body.

| Column | Type | Notes |
|---|---|---|
| `id` | `bigserial` PK | |
| `tenant` | `text NOT NULL` | its own column (Principle I: a child table carries its tenant) |
| `connection_id` | `uuid NULL` | kept after the connection is deleted |
| `app`, `scope`, `owner` | `text` | copied, so the trail reads without the connection |
| `actor` | `text NOT NULL` | who did it (a person, or `system` for a refresh) |
| `kind` | `text NOT NULL CHECK (kind IN ('connected','reconnected','renamed','chosen','disconnected','revoke_failed','refresh_refused'))` | |
| `at` | `timestamptz NOT NULL DEFAULT now()` | |
| `detail` | `text NULL` | a status code or an error class, at most 200 characters |

Retention follows the deployment's other audit tables; no sweeper in the first version.

## Waits briefly: a connect flow

In the host's key-value store under `<state>` (the agent app's Redis adapter adds the prefix `ca:flow:`), for `CONNECTED_APPS_FLOW_TTL_SECONDS` (600), taken with get-and-delete:

```json
{"tenant": "ecorp", "principal": "lan", "app": "gmail", "scope": "personal",
 "reconnect": null, "verifier": "<PKCE code verifier>", "cookie_hash": "<sha256 of the ca_flow cookie>",
 "return_to": "/#/apps/gmail", "created_at": "2026-12-25T10:00:00Z"}
```

`return_to` is a path on this site only (starts with `/`, not `//`), checked when the flow starts and again when it ends.

## The package's host seam (`connected_apps.host`)

What a host provides, once, at start-up (`connected_apps.configure(...)`):

```python
class ConnectionSource(Protocol):            # the host's pooled connection, as billing's `db.configure`
    def connection(self) -> AbstractAsyncContextManager[psycopg.AsyncConnection]: ...

class FlowStore(Protocol):
    async def put(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def take(self, key: str) -> str | None: ...          # get and delete, atomically

@dataclass(frozen=True)
class Identity:
    tenant: str
    principal: str
    can_manage_team: bool                    # the host decides (CONNECTORS_ADMINS here)
    system_run: bool = False                 # team connections only

configure(source: ConnectionSource, flows: FlowStore, settings: ConnectedAppsSettings | None = None,
          transport: httpx.AsyncBaseTransport | None = None) -> None
```

Unconfigured, every entry point raises `ConnectionsNotConfiguredError` (fail closed), as billing does.

`ConnectedAppsSettings` (pydantic-settings, inherited by the agent's `Settings`, each with a `.env.example` entry):

| Setting | Default | Meaning |
|---|---|---|
| `CONNECTED_APPS_ENABLED` | `""` (none) | comma-separated app ids this deployment offers |
| `CONNECTED_APPS_KEYS` | `""` | Fernet keys, newest first; empty means no app can be connected |
| `CONNECTED_APPS_PUBLIC_URL` | `""` | the public base the provider redirects to (`<it>/v1/apps/oauth/callback`) |
| `CONNECTED_APPS_FLOW_TTL_SECONDS` | `600` | |
| `CONNECTED_APPS_TIMEOUT_SECONDS` | `20` | per provider call |
| `CONNECTED_APPS_RESULT_MAX_CHARS` | `12000` | a tool result is cut to this after scrubbing |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | `""` | one client for the five Google apps; separate from the mail watcher's `GMAIL_*` |
| `NOTION_OAUTH_CLIENT_ID`, `NOTION_OAUTH_CLIENT_SECRET` | `""` | |
| `SLACK_OAUTH_CLIENT_ID`, `SLACK_OAUTH_CLIENT_SECRET` | `""` | the Slack app both Slack apps install; separate from specs/030's `SLACK_BOT_TOKEN` |
| `X_OAUTH_CLIENT_ID`, `X_OAUTH_CLIENT_SECRET` | `""` | |
| `FACEBOOK_APP_ID`, `FACEBOOK_APP_SECRET` | `""` | |

An app is *configured* when it is in `CONNECTED_APPS_ENABLED`, its provider's client is set (Telegram needs none), and the keys are set.

## The agent's port (`app/ports/outbound/connected_apps.py`)

Plain types, no import of the package (research.md R2):

```python
@dataclass(frozen=True)
class ToolSpec:
    tool_id: str; name: str            # name = tool_id.lower(), what the model calls
    app: str; app_name: str
    title: str; description: str
    tier: Literal["read_only", "mutating", "outward"]
    args_model: type[BaseModel]
    describe: Callable[[Mapping[str, object], str], str]
    rows: Callable[[Mapping[str, object]], tuple[tuple[str, str], ...]] | None   # the approval card's lines; None: the sentence `describe` makes
    subject: Callable[[Mapping[str, object]], str] | None      # the app and what the call is about, for its row (`catalog/steps.py`)
    summarize: Callable[[str], str | None] | None              # the call's text -> what came back, in one line

@dataclass(frozen=True)
class AccountRef:
    connection_id: str; app: str; scope: Literal["personal", "team"]; owner: str | None; display_name: str

@dataclass(frozen=True)
class Refusal:
    kind: Literal["not_connected", "needs_reconnect", "missing_scope", "account_changed", "provider_unavailable", "provider_refused"]
    app: str; app_name: str; message: str          # for the model and the person; never a provider body

class ConnectedApps(Protocol):
    def tool_specs(self, apps: Sequence[str]) -> list[ToolSpec]: ...              # configured apps only
    async def account_for(self, ctx: SecurityCtx, app: str) -> AccountRef | Refusal: ...
    async def run(self, ctx: SecurityCtx, tool_id: str, args: BaseModel, *,
                  account: AccountRef, call_id: str) -> str | Refusal: ...                      # str: scrubbed, bounded, framed; raises on a timeout

connected_apps: Slot[ConnectedApps] = Slot("connected_apps", ConnectedApps)
```

How a write's account travels (delivery PR 4): `agent` asks `account_for` for each connected-app write it is given and keeps the answer in
`State.app_accounts` (call id → `AccountRef.as_record()`); `human_approval` shows each such call with the reserved argument `ACCOUNT_ARG`
(the account's name), so the card's `("Account", name)` field and the approval id both carry it; `tools` passes the
records to the tool under `APP_ACCOUNTS_KEY`, and the tool runs on the recorded account, or refuses `account_changed` when it is no longer in use. A write that finds no account
never pauses: `agent` keeps its refusal in `State.app_refusals` and `tool_batch_guard` answers the call with it (docs/TOOL_PATTERNS.md 215). The
tool call's id crosses the port (delivery PR 7): exactly-once is the host's `idempotent()`, and the package makes from the id the key a provider
recognises a second delivery by (research.md R8). It is mixed with the tenant and the connection, so it is never a provider's id on its own.

## The first catalog

Each line is `TOOL_ID` (tier): title, then its arguments. Bounds are in the args models; descriptions are written when the tool is built and reviewed with `make prompt-check`. An optional argument (`?`) is required and
nullable in the schema, as in every tool of this repository (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 74).

Gmail and Google Calendar are **as built** (PR 7). They differ from the first design where the approval card would have hidden something: a write names what it
acts on (a reply its recipients, a label its email's subject, a changed or cancelled event its title), and code compares that name with the real item before
it writes, so a wrong id is refused instead of acting on something the person was not shown.

**Gmail** (`gmail`, prefix `GMAIL_`)
- `GMAIL_SEARCH_MESSAGES` (read_only): Search emails. `query` (Gmail search syntax, ≤ 500), `max_results` (1 to 25).
- `GMAIL_GET_MESSAGE` (read_only): Read an email. `message_id`.
- `GMAIL_CREATE_DRAFT` (mutating): Create a draft. `to[]` (emails, ≤ 20), `cc[]`, `subject` (≤ 300), `body` (≤ 20,000), `reply_to_message_id?`.
- `GMAIL_SEND_EMAIL` (outward): Send an email. As the draft, without `reply_to_message_id`.
- `GMAIL_REPLY_TO_THREAD` (outward): Reply in a thread. `message_id`, `to[]`, `cc[]?`, `body`. No `reply_all`: the card shows who gets it.
- `GMAIL_ADD_LABEL` (mutating): Label an email. `message_id`, `subject` (checked), `label` (≤ 100; created if missing; Gmail's own labels are refused: `TRASH` deletes).

Google Drive, Sheets and Docs are **as built** (PR 10). A file is named by its id or its link, and code takes the id out of the link. As above, a write carries the name or title of what it
acts on, checked against the real one.

**Google Drive** (`googledrive`, `GDRIVE_`)
- `GDRIVE_SEARCH_FILES` (read_only): `query?` (words in the name or the text; null: changed last), `kind?` (enum: document, spreadsheet, presentation, pdf, folder, picture, video), `folder_id?`, `max_results?` (1 to 50).
- `GDRIVE_GET_FILE_TEXT` (read_only): `file_id`. Google Docs, Sheets (the first sheet) and Slides exported to text, and plain text files; at most 1,000,000 bytes are read. No PDF, picture or Office file.
- `GDRIVE_CREATE_FOLDER` (mutating): `name`, `parent_id?` with `parent_name?` (checked).
- `GDRIVE_CREATE_TEXT_FILE` (mutating): `name`, `content` (≤ 100,000), `parent_id?` with `parent_name?` (checked).
- `GDRIVE_SHARE_FILE` (outward): `file_id`, `name` (checked), `email`, `role` (enum: reader, commenter, writer), `notify?` (bool; null: yes). Only a file made here: Google lets this app share no other (research.md R9).

**Google Sheets** (`googlesheets`, `GSHEETS_`)
- `GSHEETS_GET_VALUES` (read_only): `spreadsheet_id`, `range?` (A1, ≤ 100; null: `A1:Z200` of the first sheet). Its answer gives the title and the sheets' names, which a write needs.
- `GSHEETS_CREATE_SPREADSHEET` (mutating): `title`.
- `GSHEETS_APPEND_ROWS` (mutating): `spreadsheet_id`, `title` (checked), `range`, `rows` (≤ 500 rows × 50 cells, each ≤ 5,000).
- `GSHEETS_UPDATE_RANGE` (mutating): `spreadsheet_id`, `title` (checked), `range`, `rows`.
- A cell is sent as text; code makes a plain number a number and leaves the rest a text. **A formula is never written**, and a date stays a text.

**Google Docs** (`googledocs`, `GDOCS_`)
- `GDOCS_GET_TEXT` (read_only): `document_id`.
- `GDOCS_CREATE_DOCUMENT` (mutating): `title`, `content?` (plain text, ≤ 50,000).
- `GDOCS_APPEND_TEXT` (mutating): `document_id`, `title` (checked), `text` (≤ 50,000), at the end of the first tab.

**Google Calendar** (`googlecalendar`, `GCAL_`)
- `GCAL_LIST_EVENTS` (read_only): `start?`, `end?` (ISO 8601, ≤ 62 days apart; both null: today and the next 7 days), `query?`. Its answer says what the time is now and the calendar's time zone.
- `GCAL_FIND_FREE_TIME` (read_only): `start`, `end`, `duration_minutes` (15 to 480), `attendees[]?`.
- `GCAL_CREATE_EVENT` (outward): `title`, `start`, `end`, `attendees[]` (≤ 50), `description?`, `location?`, `add_video_link` (bool).
- `GCAL_UPDATE_EVENT` (outward): `event_id`, `current_title` (checked), and any of the create fields.
- `GCAL_CANCEL_EVENT` (outward): `event_id`, `title` (checked), `notify_attendees?` (bool; null: yes).
- A time with no offset is in the calendar's own time zone.

**Notion** (`notion`, `NOTION_`)
- As built (PR 11). An id is taken from an id or a link.
- `NOTION_SEARCH` (read_only): `query?` (words in the title; when no title has them: what changed last, and how the first pages begin; null: changed last), `kind?` (enum: page, database), `max_results?` (1 to 50).
- `NOTION_GET_PAGE` (read_only): `page_id`. Its title, its properties and its text as Markdown.
- `NOTION_QUERY_DATABASE` (read_only): `database_id`, `filter_property?` with `filter_equals?`, `max_results?` (1 to 100). Its columns with their types, and its rows. Code makes the filter from the column's type.
- `NOTION_CREATE_PAGE` (mutating): `parent_id` (a page or a database), `parent_title` (checked), `title`, `content?` (Markdown, ≤ 50,000). In a database it is a row with its title and text.
- `NOTION_APPEND_TO_PAGE` (mutating): `page_id`, `title` (checked), `content`.

**Slack, as the person** (`slack`, `SLACK_`)
- As built (PR 12). A conversation is named by its id or its link, never by a bare name: a name cannot be checked against what the card shows.
- `SLACK_SEARCH_MESSAGES` (read_only): `query` (words and Slack's own filters, ≤ 500), `max_results?` (1 to 50). Newest first, each with its conversation, its author and its thread.
- `SLACK_LIST_CHANNELS` (read_only): `kind?` (enum: public, private, direct; null: all), `name?` (words in the name, or in the person's for a direct message).
- `SLACK_SEND_MESSAGE` (outward): `channel_id`, `channel_name` (checked), `text` (≤ 4,000, escaped), `thread_ts?`.

**Slack bot** (`slackbot`, `SLACKBOT_`)
- As built (PR 12). Public channels only: everyone in the tenant reads through this one account.
- `SLACKBOT_LIST_CHANNELS` (read_only): `name?`.
- `SLACKBOT_READ_CHANNEL` (read_only): `channel_id`, `max_messages?` (1 to 50; null: 15). Only a channel the bot was invited to.
- `SLACKBOT_POST_MESSAGE` (outward): as `SLACK_SEND_MESSAGE`.

**Telegram** (`telegram`, `TELEGRAM_`)
- As built (PR 13). A chat is named by its number, or the @name or link of a public group or channel: a bot cannot list its chats.
- `TELEGRAM_GET_BOT` (read_only): who the bot is.
- `TELEGRAM_GET_CHAT` (read_only): `chat_id`. Its name, which a send needs.
- `TELEGRAM_SEND_MESSAGE` (outward): `chat_id`, `chat_name` (checked), `text` (≤ 4,096, sent as it is), `silent?` (bool).

**X** (`x`, `X_`)
- `X_GET_MY_POSTS` (read_only): `max_results` (5 to 100).
- `X_CREATE_POST` (outward): `text` (≤ 280; longer is refused, not cut).
- `X_REPLY_TO_POST` (outward): `post_id`, `text`.

**Facebook Page** (`facebook`, `FB_`)
- As built (PR 15). The Page's comments come with its posts, so no tool is needed to find one.
- `FB_LIST_PAGE_POSTS` (read_only): `max_results?` (1 to 50; null: 10). Each post with up to 5 of its newest comments and their ids.
- `FB_PUBLISH_PAGE_POST` (outward): `message` (≤ 10,000), `link?` (https only, no user name in it).
- `FB_PUBLISH_PAGE_PHOTOS` (outward): `message` (≤ 10,000), `pictures` (1 to 10, each a Google Drive `file_id` and its `name`, checked). JPEG, PNG, GIF, BMP or TIFF, each up to 4 MB. Reads through the Google Drive account in use (`ToolDefinition.source`), so it is offered only where Drive is. The host waits 45 s for it (`timeout_seconds`).
- `FB_PUBLISH_PAGE_VIDEO` (outward): `message` (≤ 10,000), `video` (a Google Drive `file_id` and its `name`, checked). MP4 or MOV, up to 30 MB (ours: what fits in the time). As above, 45 s included.
- `FB_REPLY_TO_COMMENT` (outward): `comment_id`, `comment` (how it begins, checked), `message` (≤ 8,000).

45 tools in all: 19 read, 11 mutating, 15 outward.
