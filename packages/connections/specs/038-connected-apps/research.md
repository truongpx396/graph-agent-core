# Research: connected apps (038)

Phase 0 of [plan.md](plan.md). Each section is one decision, with a **Decision**, its **Rationale** (written into the decision where it is one line) and the **Alternatives considered**.

The code facts here were read from this repository on 2026-12-25: the billing package and its seam, the connectors port, the Gmail source, Telegram's account linking, `build_graph`'s tool binding, the MCP client, the front door's `routes.json` and gateway Caddyfile, and the constitution. Provider facts marked **(verify)** come from memory of the provider's documentation, not from a run or a reading on the day. The task that first touches a provider reads its current documentation and corrects this file (tasks.md says which task).

## Unknowns from the Technical Context, and where each is resolved

| Unknown | Resolved in |
|---|---|
| Can tools reach a self-contained package, given the constitution's package rule? | R2 (yes, through a port; a constitution PATCH is proposed) |
| Who makes the agent tools, the package or the host? | R3 |
| Which account a call uses, and when that is decided | R4, R15 |
| How a connect is protected against a link passed to someone else | R5 |
| How credentials are protected, and how keys rotate | R6 |
| Where a pending connect waits | R7 |
| The duplicate story for every write (Principle IV) | R8 |
| Google scopes, verification and the 7-day refresh token in Testing | R9 (all five checked in the documentation; none run live) |
| How many tools a small model can be given | R10 (measured in a task before the assistant ships with every app) |
| How a non-FastAPI host serves the HTTP side | R11 |
| How the web screens stay separable | R12 |
| Provider specifics: Notion, Slack, Telegram, X, Facebook | R13 (verify, per provider task) |
| Front door classes for the new routes | R14 |
| Who may approve a call on a personal account | R15 |

## R1. Build the integrations, or use Composio behind the seam

**Decision**: call each provider directly from `packages/connections/`.

**Rationale**:
- The core must run offline against local services (constitution, "LLM access"; the same spirit applies to the stack). A hosted broker would make every connected-app call depend on a third party and put every person's tokens in its hands.
- Principle III asks for a small typed tool set; Composio's catalog would still have to be wrapped tool by tool, so most of the work (schemas, descriptions, display, idempotency) is the same.
- Principle IV's second layer (an idempotency key at the target) needs control over the exact request, for example a client-chosen Calendar event id.

**Alternatives considered**: Composio's SDK as the only implementation. It is quick to start, but makes credentials, uptime and pricing someone else's and adds an account per deployment. **Kept open**: the package's provider seam (`ProviderClient`, data-model.md) is narrow enough that a `composio` provider could implement it later for apps this package does not cover.

## R2. A self-contained package, and the constitution's rule about tools

**Decision**: `packages/connections/`, import name `connected_apps`, built to the constitution's "Self-contained packages" rules exactly as `packages/billing/` is: src layout, own `pyproject.toml`, own tests, own SQL, own settings class, own metrics, found by path (Makefile `PYTHONPATH`, pytest `pythonpath`, mypy `mypy_path`), not in the lock file. The host reaches it through `app/connections_integration/` only.

**The rule that needs care**: the constitution says of a self-contained package that "no module that defines or serves a tool may import it or its integration package". That sentence was written for billing (a tool must never move money). Here tools are the point. The design keeps to the sentence as written:

- A port, `app/ports/outbound/connected_apps.py`, holds a Protocol and plain data types the tools need (`ToolSpec`, `AccountRef`, `ToolOutcome`). It imports nothing from the package.
- The adapter that implements it lives in `app/connections_integration/` and is bound in `app/bootstrap.py::adapters()`. `bootstrap` is not a tool module.
- The tool module (`app/domains/shared/app_tools.py`) imports only the port, reads `connected_apps.get()` at call time, and never imports `connected_apps` (the package) or the integration.

The plan still proposes a PATCH to the constitution (through `/speckit-constitution`, its own PR) that says per package what may reach it: billing never from a tool; connections from a tool only through its port. A sentence that holds only by a reading of "import" should say what it means.

**Alternatives considered**: a module under `app/` (`app/connections/`). Simpler today, but the user asked for something they can lift into another project, and the billing package showed that a boundary held by tests is the only kind that survives.

## R3. Where an agent tool is made

**Decision**: the package describes tools as **data** (`ToolDefinition`: Tool ID, title, description, tier, a Pydantic args model, the scopes it needs). The host turns each into a LangChain `StructuredTool` in one place (`app/domains/shared/app_tools.py`), adding the injected `tool_call_id`, the `ToolDisplay`, `ctx_or_refuse`, `idempotent()` and `arun_with_timeout`.

**Rationale**: the package must not depend on LangChain (FR-032); another project may use a different agent framework. The host already has one way to build a safe tool (`.claude/rules/side-effect-tools.md`), and this keeps every connected-app tool on it.

**Principle III check**: these tools are made from a reviewed catalog in code when the domain is built, not by the model at run time. Each has a fixed operation and a typed schema. The model picks arguments, never the operation, the account or the target identity.

**Alternatives considered**: one generic `call_app_tool(tool_id, args_json)`. It would put the operation in a model-written string and the arguments in untyped JSON, exactly what Principle III forbids.

## R4. Which account a call uses

**Decision**: code chooses, in this order: the turn owner's personal connection of that app marked *in use*; else the tenant's team connection marked *in use*; else `not_connected`. A system run looks at team connections only. For a write, the choice is made when the call pauses and recorded with the pause (R15), so the approval card can name the account. If the chosen connection changed between pause and approval (disconnected, another chosen), the call returns `not_connected` or `account_changed` rather than act on another account. A read makes the choice when it runs.

**Alternatives considered**: an `account` argument the model fills. The model would choose whose mailbox to send from, which is a target identity (Principle III: derived by code).

## R5. Binding the OAuth `state` to the browser

**The attack**: Mallory starts a connect for Gmail and sends the provider's consent link to Lan. Lan, signed in to Google, grants access. The callback carries Mallory's `state`, so without more the app saves Lan's mailbox as Mallory's connection.

**Decision**: the start endpoint (called by the signed-in web client) returns the provider URL and sets a cookie `ca_flow=<random>` (HttpOnly, Secure, SameSite=Lax, Path=`/v1/apps/oauth/`, 10 minutes). The flow record in the key-value store holds a hash of that value. The callback is a top-level GET from the provider's redirect, so a Lax cookie is sent; it must match, or nothing is stored. Lan's browser never had Mallory's cookie.

**Also**: the callback page names what was connected ("Gmail account lan@example.com is now connected for *Lan Tran*"), so a mistake is visible.

**Alternatives considered**: a confirmation page alone (Telegram's answer, ACCESS_PATTERNS 94). It works where the bot cannot set a cookie in the person's browser. Here we can, and a cookie fails closed without asking the victim to read anything.

## R6. Sealing credentials

**Decision**: Fernet from `cryptography` (already a dependency, used by Telegram and Slack linking) with `MultiFernet` over `CONNECTED_APPS_KEYS` (comma separated, newest first). A row records which key id sealed it, so an operator can see what is left to reseal; a refresh reseals with the newest key.

**Why not the database's crypto**: `pgcrypto` would put the key in SQL text and its logs. The key stays in the process environment of the API (callback) and the agent workers (tool calls); nowhere else needs it.

**Alternatives considered**: a secrets manager (Vault, a cloud KMS). Right for a large deployment, and the vault is one class behind a Protocol so it can be swapped; not a dependency for the first version.

## R7. Where a pending flow waits

**Decision**: in a short-lived key-value store the host injects (`FlowStore` Protocol: `put(key, value, ttl)`, `take(key)` = get-and-delete). The agent app gives it Redis (`SET EX`, `GETDEL`). A test gives it a dict.

**Rationale**: a flow lives 10 minutes and must be single use; that is what `GETDEL` is. A table would need a sweeper and a race-free claim.

## R8. Duplicate story per app (Principle IV)

The first layer is the same everywhere: `idempotent()` keyed by the provider-assigned `tool_call_id`. The second layer, at the target, depends on what the provider offers:

| App | Write | Target-side key | If none |
|---|---|---|---|
| Google Calendar | create event | a client-chosen event `id` (base32hex of a `uuid5` over tenant, connection and call id); Google refuses a duplicate insert with 409, reason `duplicate` | n/a |
| Google Calendar | update, cancel | naturally idempotent (same fields, same state; deleting a deleted event is 410, read as done) | the guests of a changed event may be emailed twice |
| Google Drive | create folder or file | `appProperties.ca_call=<the call's key>`; searched for before create | a search that lags behind a file made a moment before: a second file; **disclosed** |
| Google Drive | share | who has access is read first, so a second delivery finds it done and emails nobody | on a shared drive Google does not list them: the email may be sent twice |
| Google Sheets | create | as Drive: made through the Drive API, because the Sheets API takes no key | as Drive |
| Google Sheets | append rows | none | first layer only; **disclosed** |
| Google Sheets | update range | naturally idempotent | n/a |
| Google Docs | create | as Drive, with its text in the same request (Drive imports plain text) | as Drive |
| Google Docs | append text | none | first layer only; **disclosed** |
| Gmail | create draft | an `X-Connected-Apps-Call` header holding the call's key; the 10 newest drafts are read for it before create | more than 10 newer drafts between the two deliveries: a second draft; **disclosed** |
| Gmail | send, reply | the same header, looked for in the 10 newest sent messages before sending | more than 10 newer sent messages, or a Sent list that lags, can still send twice; **disclosed** |
| Gmail | label | naturally idempotent | n/a |
| Notion | create page, append | none: no key is documented, and Notion says a write answered 503 may have been saved | first layer only; **disclosed**. A 5xx is reported as an outcome nobody knows |
| Slack, Slack bot | post | none (`chat.postMessage` has no key) | first layer only; **disclosed** |
| Telegram | send | none | first layer only; **disclosed** |
| X | post, reply | an `Idempotency-Key` header holding the call's key: X replays its first answer for it, but only "when enabled for the calling app", and does not say when that is | counted as first layer only; **disclosed** |
| Facebook | publish, reply | none | first layer only; **disclosed** |

**Why not a derived `Message-ID` for Gmail** (the first design; changed in PR 7). Google does not document what it does with a `Message-ID` a client sets, and the reports there are say it is replaced and the client's kept as `X-Google-Original-Message-ID` ([comp.mail.sendmail](https://groups.google.com/g/comp.mail.sendmail/c/gkRdBwka4iw), [ConnectOnion](https://docs.connectonion.com/blog/gmail-kept-the-body-and-changed-the-id)). `rfc822msgid:` would then never find the first send, and the guard would look right and do nothing. The same reports say other headers survive. **Not yet seen on a real mailbox** (T077): if the header is dropped too, a second delivery sends twice.

A tool's own timeout surfaces as `MutatingToolTimedOutError` and the agent is steered to a read tool (Gmail Sent, Calendar list, Drive search, the Page's posts) to check. Nothing is retried automatically.

## R9. Google: one client, scopes per app

**Decision**: one Google OAuth client for the five Google apps. Each app asks for its own scopes, so connecting Calendar does not ask for Gmail. `include_granted_scopes` is **not** sent (it was in the first design): with it, the token Calendar gets would also open the mailbox the person connected earlier. Each Google app is still its own connection row, because a person may connect Gmail from one account and Calendar from another.

Scopes, chosen per tool (checked against Google's documentation on 2026-12-27):

- Gmail: `gmail.modify` alone. Labelling a message needs it (`gmail.labels` only manages the labels themselves), and it covers the other five tools, so asking for narrower scopes beside it asks for nothing less. Google classes it as **restricted**, as it does `gmail.readonly` and `gmail.compose`: production needs verification and a security assessment. An operator who wants less has to drop the label tool first.
- Drive: `drive.readonly` to search and read the person's files (**restricted**, so the same verification as Gmail) and `drive.file` (non-sensitive) to make files. `drive.file` reaches only what this app made or was handed, so **the assistant cannot change, delete or share a file the person already had**. The full `drive` scope could, and costs no more to verify (it is restricted too); it is not asked for, because a wrong or injected call could then share or overwrite anything in the Drive. An operator who wants "share any file" has to choose that. Whether an app with these two scopes may add a file to a folder it did not make is not in the documentation: the tool tries, and explains a refusal.
- Sheets, Docs: `spreadsheets` and `documents` (both sensitive; each covers every file of its kind), plus `drive.file` for create.
- Calendar: `calendar.events`, and `calendar.freebusy` because `calendar.events` does not cover the free/busy query. How Google classes the two was not found in its documentation; the Cloud Console says it when they are added.
- All: `openid` and `userinfo.email`, to name the account.

**A development trap**: while the consent screen is *External* and *Testing*, refresh tokens expire after 7 days (only a client asking for nothing but the name, email and profile scopes is exempt). A connection that dies after a week in development is this, not a bug; the quickstart says so. Other ends of a refresh token: six months unused, a password change when it holds Gmail scopes, and more than 100 live tokens for one account and client.

**What else the documentation settled** (read 2026-12-27):

- A person can untick a scope on the consent page, so what was granted is read from the token response's `scope`, never assumed from what was asked. A tool whose scope is missing answers `missing_scope`.
- The `id_token` needs no signature check when it comes straight from the token endpoint over HTTPS. That is the only place `identify` takes one from.
- **Revoking is per project, not per token**: it removes every scope the person granted the project and invalidates the tokens of all its clients. Disconnecting Gmail by revoking would therefore also kill the Calendar connection of the same Google account. Disconnect revokes only when no other connection of the tenant acts through that account (`manage.py`, PR 8).
- Not found: whether a web-server client may send PKCE (it is sent; the page for installed apps documents it), and whether a deleted event's id can be used again. Both are for the live run (T077).

## R10. How many tools a model is given

The assistant domain that opts into all eleven apps would bind about 45 tools. A small local model choosing among 45 is unmeasured here. After PR 10 it is 24 tools for five apps, 18,225 characters of schema: under what finance sends today (20,467 for 21 tools), and still not measured on a model. After PR 11 it is 29 tools for six apps, 21,395 characters: 5% over finance. Measured with those 29 on the hosted `chat` model (2026-12-27, `scripts/checks/prompt_behaviour.py`): 22 of the assistant's 24 cases pass. One failure reads the calendar before it drafts an email that asks about noon; the other quotes the prompt, which the output check stops. The local model has not been measured. After PR 12 it is 35 tools for eight apps, 25,145 characters. Measured the same day with the same checker: 27 of 29 cases pass, all five of the new Slack ones among them. The two that fail also failed with 29 tools: the quoted prompt (0 of 5 runs, before and after), and "any unread emails from today?", which now and then reads the calendar first (4 of 5 runs before, 3 of 5 after). After PR 13 it is 38 tools for nine apps, 26,486 characters: 29 of 32 cases, all three new ones among them. The same two failed, and a pasted Notion database was once read as a page (4 of 5 runs, 5 of 5 before); that read now says which tool to use.

**Decision**: (1) a domain binds only the apps its manifest names; (2) `CONNECTED_APPS_ENABLED` hides apps an operator has not set up, and an unconfigured app contributes no tools; (3) before the assistant domain ships with all apps, `make probe-tools` and `make prompt-check` run with the full set, and the result is recorded in the quickstart. If the measurement is bad, the fallback is narrower domains (a "mail and calendar" domain, a "docs" domain) rather than a generic router tool (R3).

**Alternatives considered**: binding only the apps the person has connected, per turn. It would make the bound tool set, and so the prompt version and the cache key, differ per person per turn, and the graph binds tools once per domain (`build_graph`). The `not_connected` result does the same job without that cost.

## R11. Framework-free handlers

**Decision**: the package's `connected_apps.http` exposes async functions (`list_apps(identity, query)`, `app_detail(identity, app_id)`, `start_connect(identity, app_id, scope, return_to) -> (url, cookie)`, `complete_connect(query, cookie) -> outcome`, `connect_secret(...)`, `rename`, `choose`, `reconnect`, `disconnect`), taking and returning dataclasses. The agent app's FastAPI router (`app/adapters/inbound/api/routers/apps.py`) maps them in about 150 lines. Another host maps them to its own framework.

**Alternatives considered**: a FastAPI router inside the package. Billing ships one as an extra, but identity, error shapes and OpenAPI tags are the host's here, and the router is the part least likely to transfer.

## R12. The web feature

**Decision**: `web/src/features/apps/` (pages, components, queries) importing only `web/src/shared/` and the generated API types; `web/src/test/architecture.test.ts` gets the rule. Logos are local SVG assets in the package (served by the API under `/v1/apps/{id}/logo`) or the web client; nothing is loaded from a third party at run time (constitution, "Web client").

**Alternatives considered**: an npm package. The feature module is the unit to lift; packaging it is a later step if a second project uses it.

## R13. Provider notes

- **Notion** (read 2026-12-27: developers.notion.com `docs/authorization`, `reference/revoke-token`, `reference/versioning`, `docs/upgrade-guide-2025-09-03`, `reference/post-page`, `reference/update-page-markdown`): a public connection; during consent the person picks which pages to share, so search sees only those.
  - *Tokens*: the token endpoint takes JSON with HTTP Basic. The answer has an access and a refresh token and **no expiry**, and a refresh replaces both. So the access token is used until Notion refuses it, then renewed once; refreshing at every call, as for a provider that forgot to say, would replace the pair each time. No PKCE and no scopes are documented: what a connection may do is set in the developer portal.
  - *Revoke*: there is an endpoint (the first design thought there was none). It takes an access token. Whether the refresh token goes with it is not documented.
  - *Who*: the account is the workspace and the person, not `bot_id`: whether that is the same after signing in again is not documented, and a reconnect must end on the same account.
  - *Version*: `2026-03-11`, not the newest (`2026-12-01`), whose database query answers with titles only unless each column is asked for. Notion says it has no plan to stop older versions.
  - *Databases*: rows and columns are in a data source inside the database. Search gives the data source's id, a link the database's; both are taken.
  - *Text*: pages are read and written as Markdown through Notion's own endpoints, so there is no block converter here. A new page's text that starts with its only `# heading` loses it, also when a title is given (found live, not documented): docs/TOOL_PATTERNS.md 212.
- **Slack** (read 2026-12-27, docs.slack.dev: `authentication/installing-with-oauth`, `/using-token-rotation`, `/using-pkce`, and the reference of each method used). Not yet run against the real Slack.
  - *Two tokens*: `oauth.v2.access` gives a person's under `authed_user` (asked for with `user_scope`) and a bot's at the top (`scope`), both scopes separated by commas. Asking for user scopes alone is allowed.
  - *PKCE* is offered, but turning it on makes the Slack app a public client for good, so it stays off. A redirect must be https.
  - *Expiry*: a token lasts for ever, unless the Slack app turned token rotation on, which cannot be turned off again; then it lasts 12 hours and each refresh replaces the refresh token. Both are handled. Slack does not show where the answer to a **person's** refresh has its tokens, so both places are read.
  - *Revoke*: `auth.revoke` withdraws the token it is given. For the bot it also takes it out of its channels; the app stays installed, which is the workspace admin's to undo.
  - *Refusals* come with HTTP 200 and `"ok": false`; only the rate limit is a 429.
  - *Search*: `search.messages` is marked legacy in favour of the Real-time Search API, not withdrawn.
  - *Limits*: an app installed outside its own workspace that is not in Slack's Marketplace may read a channel once a minute, 15 messages at a time. An app a company makes for itself is exempt.
- **Telegram** (read 2026-12-27, core.telegram.org/bots/api, `/bots/faq`, `/bots/features`). Run once against the real Telegram, 2026-12-28 (quickstart.md section 4).
  - *Who*: `getMe` checks a pasted token and gives the bot's username, which names the connection.
  - *The token* is part of every URL (`/bot<token>/method`). A new one is asked of @BotFather with `/token`; no API method withdraws one, so disconnect forgets it and says that it still works.
  - *Chats*: no method lists a bot's chats. `getChat` takes a number, or the @name of a public group or channel; not a person's @name. A public channel is found by a bot that is not in it.
  - *Errors*: `ok`, `error_code` and `description`. The texts are not documented, nor that a bot cannot write first to a person who has not started it; the tools turn both into what to do.
  - *Updates*: reading them confirms them, so a second reader would take them from the person's own program. Nothing here reads them.
- **X** (read 2026-12-28, docs.x.com: OAuth 2.0 user context, pricing, response codes, and the reference of each endpoint used). Not yet run against the real X.
  - *API, not MCP*: X has an official MCP server (`https://api.x.com/mcp`). Its documentation does not list creating a post among its tools, and it allows one live grant for each app and person, so a second client would end this one's. The API gives the person's own post, its price and its refusals.
  - *Sign-in*: OAuth 2.0 with PKCE and a confidential client, scopes `tweet.read tweet.write users.read offline.access`. A code is good for 30 seconds, an access token for two hours; the refresh token comes only with `offline.access`, so an account that did not get one is not stored. Revoke: `/2/oauth2/revoke`.
  - *Price*: pay per call, from credit the app's owner buys; no free allowance is documented. Prices are in quickstart.md section 2. Out of credit is a 402, which the tools report as the operator's to fix.
  - *Replies*: since 2026-02-23 an app on the self-serve plan may reply only to a post whose author mentioned the account or quoted one of its posts. Anything else is a 403, which the tool explains.
  - *Length*: 280, counted by X's own table: many accented letters, Asian letters and emoji are 2, a link is 23. The longer posts of X Premium are not offered.
  - *Names*: a query asks for `post.fields`; the object in the path is still `tweets`.
- **Facebook** (read 2026-12-28, developers.facebook.com, Graph API v27.0: the manual login flow, long-lived tokens, user permissions, Pages posts and comments, error handling), and run once against the real Facebook on 2026-12-29.
  - *API, not MCP*: Meta's MCP servers are for ads, WhatsApp and developer tools. None covers a Page's posts.
  - *Sign-in*: `pages_show_list`, `pages_read_engagement`, `pages_read_user_content`, `pages_manage_posts`, `pages_manage_engagement`. No PKCE. The person may untick any of them and the answer does not say which, so `/me/permissions` is read. `auth_type=rerequest` asks again for what was declined, which a reconnect needs.
  - *Which token is kept*: the sign-in's short token is traded for a long-lived one, whose Pages come with tokens that have no end. Only the chosen Page's token is stored; the person's is dropped.
  - *Which Page*: `/me/accounts` lists what the person shared. One is connected at once; of several, the person picks (contracts/http-api.md).
  - *Revoke*: `DELETE /{user}/permissions`, which takes the app's own token, so nothing of the person's is kept for it. It ends every Page of that person's at once: the id stored is `<user>/<page>`, and it is not called while another one is used.
  - *Refusals* are a `code` in the body: 190 the token, 4, 17, 32, 341, 613 and 80001 too many calls, 10 and 200 to 299 a permission, 506 the same post twice, 368 blocked.
  - *Not documented, and seen to work*: the token endpoint takes a POST (its examples are GETs, which would put the secret in a URL), and a Page's token is taken in an `Authorization` header.
  - *Facebook Login for Business* is what a new app gets. Meta advises it a configuration (`config_id`) in place of `scope`; `scope` is still accepted, and gives a person's token as before.

## R14. The front door

The callback `GET /v1/apps/oauth/callback` carries no bearer token. It is `public` in `services/authlimit/routes.json`, and its block in `deploy/shared/caddy/gateway.caddyfile` does `import address_limit signin`, so it is charged to the caller's network address the way the sign-in endpoints are. The logo route is `public` too (an `<img>` sends no token, and a logo is no one's data). Every other `/v1/apps*` route needs the person's token: reads in the `read` class, connect, reconnect, rename, choose and disconnect in the `upload` class, as `/v1/connectors` is.

## R15. Owner-only approval for a personal connection

A pause already records its tool calls, and a tool does not run before it is approved. So when `human_approval` builds the card for a connected-app call, it asks the port which connection the call would use (R4) and records that connection's id, owner and display name with the pause, beside the call. When the approved call runs, the tool checks it is still that connection and refuses with `account_changed` otherwise. The resume path (`/chat/resume`, `app/core/session_access.py` for shared conversations) refuses a decision on a pause holding a personal-connection call unless the decider is that connection's owner. This narrows who may approve, so it can only remove permission (Principle II); it never adds an approver.

## R16. Google's API or Google's MCP servers

**Decision** (2026-12-28): the five Google apps move from Google's REST APIs to its Workspace MCP servers, one at a time, behind `CONNECTED_APPS_GOOGLE_MCP`, and all of them before **2027-02-01**. The servers are the transport only. The model is still offered this package's own tools, with their cards, checks and approvals, and never a server's list. The other apps stay on their APIs.

**Why the API first.** What this package owns is the account a call runs on, the card a person approves, the check that an id is what the card named, and the guard against a second delivery. An API gives all four. An MCP server is made for a model to choose from its tools directly, and it changes its tools when it likes.

**Why that changed for Google.** Its [Workspace AI Tools Addendum](https://workspace.google.com/terms/ai-tools.html) (read 2026-12-28, last modified 2026-12-21) takes effect on 2027-02-01: a tool driven by an AI agent must reach Workspace data through a Google MCP server (its [tiers page](https://developers.google.com/workspace/tools-safety) also names its command line). It is a rule about who may call, not a technical limit: the REST calls may go on working and break the terms. Exempt is a project used only inside one Google Workspace organisation, certified by its administrator. A deployment in that position may stay on REST.

**What the servers are** (read from the setup guides, the elicitation guide and each server's own `tools/list`, 2026-12-28; run with one test account the same day):

- One address per product (`https://gmailmcp.googleapis.com/mcp/v1`). Stateless: one POST per call and no `initialize`. The answer is JSON or an event stream. Protocol `2026-07-28` wants the method and the tool's name in the headers too (`Mcp-Method`, `Mcp-Name`): without them every call is HTTP 400 `-32020`. Google's guide does not say so.
- The OAuth client must have **Use this client for an AI-powered agent** selected, and the product's MCP service enabled in the same project. Without the first Google calls the token invalid, which looks like an account that must reconnect; without the second it answers 403 with its whole tool list. Both are logged with the cause.
- The scopes this package asks for are enough: `gmail.modify` is among the Gmail server's.
- 5,000 requests a day for each project and product at no charge; some tools count as several. More is paid for from the first request (from 2027-04-01).
- **Google asks the person itself.** For an action such as mail to someone else, the server does nothing and answers `input_required` with a question. The guide says the host must show it. So this package may not answer it from the approval the person already gave, and there is no dry run that would let one card hold both. An administrator can also block an action, or have reads confirmed.

**What moves, and what is lost, tool by tool.** An action Google always asks the person about stays on REST until its question can be shown. That is decided before the server is asked, never after it said no: going around a question that was put would be answering it.

| Tool | Over MCP | Compared with REST |
|---|---|---|
| Gmail search | `search_threads` | finds conversations and does not say which email of one matched; Google leaves out what it holds to be unsafe, and says how many only sometimes |
| Gmail read | `get_message` | no `Reply-To` header, so an answer goes to the sender; no size for an attachment |
| Gmail draft | `create_draft` | no header can be set, so R8's mark is lost. The 20 newest drafts (the server lists them newest first) are read for one with the same people, subject and words. A person who asks for the same draft twice gets one |
| Gmail label | `label_message` | the same |
| Gmail send, reply | **still REST** | Google asks its own question for these, and the app cannot show it yet. No header either: R8's guard against a second send goes when they move |
| Calendar list | `list_events` | the same, if the server lists each day of a repeating event (not documented; a series listed as one event is marked) |
| Calendar free time | `list_events`, and `suggest_time` for other people | there is no free/busy call. The server suggests times instead of giving who is busy, and does not say whether it counts the person themselves, so their own events are read and only times that suit both are kept. There may be other times than those listed |
| Calendar create, change | `create_event`, `update_event`; **with guests, REST** | no id can be given to a new event, so R8's 409 guard is lost. An event with the same title and times is the one |
| Calendar cancel | **still REST** | Google's guide has a question for every deletion |
| Drive search, read | `search_files`, `read_file_content` | the server also reads PDF, Office files and pictures; the tool's words to the model do not say so yet. How it lays out a text may change |
| Drive folder, text file; new document, new spreadsheet | `create_file` | the same: the file carries the call's key |
| Drive share | **still REST** | always asked |
| Docs read, create, add text | `read_doc`, `create_file`, `update_doc` | the same in a private document. In a shared one Google asks, so nothing is done |
| Sheets read | `get_values` | the same |
| Sheets change cells | **still REST** | `update_values` takes a text as if a person typed it, with no choice to say otherwise: `008` was stored as the number 8 |
| Sheets add rows | **still REST** | the server does not say whether it inserts rows or writes over what is below the table |

**Open**: showing Google's question (tasks.md, Phase 19); a way to write cells exactly (`update_spreadsheet` may offer one: REST's `updateCells` takes a value by its type); the guard for a second send; and the Addendum's rules on what is kept. It forbids keeping data obtained this way after an account is disconnected, and here a conversation keeps what a tool answered until the conversation is deleted. That needs a decision by whoever runs a deployment, and it is not solved here.

**Alternatives considered**: offering the servers' tools to the model through the app's MCP client (loses the cards, the account chosen by code and the checks); the `mcp` SDK in this package (a dependency and a session for what is one POST); moving every tool now (a send would always end in "confirm it in Gmail yourself").
