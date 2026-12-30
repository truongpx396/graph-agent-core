---

description: "Task list for connected apps (038)"
---

# Tasks: Connected apps

**Input**: Design documents from `specs/038-connected-apps/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/http-api.md](contracts/http-api.md), [quickstart.md](quickstart.md)

**Tests**: included. The constitution (Principle VII, "Definition of done") and CLAUDE.md require every behavior change to land with its tests, so each phase writes its tests first and sees them fail.

**Organization**: one phase is one pull request. The phases follow the user stories, in priority order, with the per-provider phases placed where their dependencies allow. The plan's "Delivery" table lists the same PRs. Every phase ends with `make lint typecheck test` green, plus `make test-connections-package` from Phase 2 on.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on an unfinished task)
- **[Story]**: the user story a task serves (US1 to US7, spec.md)
- Paths are from the repository root. `pkg/` below means `packages/connections/src/connected_apps/`, and `pkgtests/` means `packages/connections/tests/`. The task text writes them out in full.

---

## Phase 1: Setup (PR 1, part 1)

**Purpose**: the package exists, is found by path, and cannot import the app.

- [x] T001 Move `specs/038-connected-apps/*` to `packages/connections/specs/038-connected-apps/` and leave `specs/038-connected-apps/README.md` as a pointer, worded like `specs/010-credit-billing-readiness/README.md`
- [x] T002 Create `packages/connections/pyproject.toml` (name `connected-apps`, `requires-python = ">=3.11"`, `dependencies` = `psycopg[binary,pool]`, `pydantic`, `pydantic-settings`, `httpx`, `cryptography`, `opentelemetry-api`, with the same version ranges as `packages/billing/pyproject.toml`; extra `test` = `pytest`, `pytest-asyncio`), modeled on `packages/billing/pyproject.toml`
- [x] T003 [P] Create `packages/connections/README.md` (one page: what it is, what a host provides, the boundary) and `packages/connections/src/connected_apps/__init__.py`, `py.typed`
- [x] T004 Add the package to the path everywhere billing is: `Makefile` line `export PYTHONPATH`, `pyproject.toml` (`[tool.pytest.ini_options] pythonpath`, `[tool.ruff] src`, `[tool.mypy] files` and `mypy_path`, coverage `source`)
- [x] T005 Add `test-connections-package` (the package's hermetic tests from its own directory) and `connections-migrate` to `make/test.mk` and `make/admin.mk`, and run the package tests as part of `make test`, as `test-billing-package` is

## Phase 2: Foundational (PR 1, part 2)

**Purpose**: what every story needs: the boundary held by tests, settings, catalog types, vault, store, schema, the host seam, and the app's wiring. No route, no tool and no screen yet.

**⚠️ CRITICAL**: no user story work can begin until this phase is complete.

### Tests first

- [x] T006 [P] Write `packages/connections/tests/test_boundary.py`: fails if any module under `packages/connections/src/connected_apps/` imports `app`, `scripts`, `credit_billing`, or a third-party module not covered by `pyproject.toml` `dependencies` (copy the method of `packages/billing/tests/test_boundary.py`)
- [x] T007 [P] Write `tests/connections/test_connections_core_boundary.py`: fails if anything under `app/` or `scripts/` outside `app/connections_integration/` imports `connected_apps`, and if any module that defines a tool (`app/domains/**`, `app/agent/tools/**`) imports `connected_apps` or `app.connections_integration` (copy the method of `tests/billing/test_billing_core_boundary.py`)
- [x] T008 [P] Write `packages/connections/tests/test_vault.py`: seal and open round trip; a newer key first in `CONNECTED_APPS_KEYS` still opens a row sealed by an older one and reports the older `secret_key_id`; a row no key opens raises `VaultCannotOpenError`; empty keys refuse to seal
- [x] T009 [P] Write `packages/connections/tests/test_catalog_rules.py` over a fake two-app catalog: unique app ids; every Tool ID matches `^[A-Z][A-Z0-9_]{2,63}$` and starts with its app's prefix; every write has `describe` and an `idempotency` in `{"target_key","natural","first_layer_only"}`; every `str` field of every args model has `max_length`; no field is `dict` or `Any`; every scope a tool `needs_scopes` is in its app's method `scopes`
- [x] T010 [P] Write `packages/connections/tests/test_store.py` (hermetic, against the store's SQL through a fake connection that records statements and parameters): every statement includes `tenant`; personal reads include `owner`; `upsert_connection` uses the unique key `(tenant, app, scope, COALESCE(owner, ''), provider_account_id)`; choosing `in_use` clears the previous one in the same transaction
- [x] T011 [P] Write `tests/integration/test_connected_apps_store.py` (marked `integration`, real Postgres via testcontainers): the schema applies twice cleanly; the two unique indexes hold; two tenants and two people never see each other's rows
- [x] T012 [P] Write `tests/core/test_connections_package_copies.py`: `postgres-init/50-connected-apps.sql` equals `packages/connections/src/connected_apps/sql/001-connections.sql`, modeled on `tests/core/test_billing_package_copies.py`

### Implementation

- [x] T013 [P] Implement `packages/connections/src/connected_apps/settings.py`: `ConnectedAppsSettings` with every setting in data-model.md's settings table and its default (`CONNECTED_APPS_ENABLED` "" , `CONNECTED_APPS_KEYS` "", `CONNECTED_APPS_PUBLIC_URL` "", `CONNECTED_APPS_FLOW_TTL_SECONDS` 600, `CONNECTED_APPS_TIMEOUT_SECONDS` 20, `CONNECTED_APPS_RESULT_MAX_CHARS` 12000, and the provider client ids and secrets)
- [x] T014 [P] Implement `packages/connections/src/connected_apps/host.py`: `ConnectionSource`, `FlowStore`, `Identity` exactly as data-model.md "The package's host seam"; and `configure()` in `__init__.py`; every entry point raises `ConnectionsNotConfiguredError` until configured
- [x] T015 [P] Implement `packages/connections/src/connected_apps/catalog/types.py` (`OAuth2Method`, `SecretMethod`, `ToolDefinition`, `AppDefinition`, `Tier`, `Scope`, `CATEGORIES`) and `catalog/registry.py` (`all_apps()`, `enabled_apps(settings)`, `is_configured(app, settings)`, `tool(tool_id)`), with no app registered yet; make T009 pass
- [x] T016 [P] Implement `packages/connections/src/connected_apps/vault.py` with `MultiFernet` over `CONNECTED_APPS_KEYS` (newest first) returning `(sealed, key_id)`; make T008 pass
- [x] T017 Write `packages/connections/src/connected_apps/sql/001-connections.sql`: `ca_connections` and `ca_connection_events` exactly as data-model.md, including `CHECK (scope IN ('personal','team'))`, `CHECK ((scope = 'personal') = (owner IS NOT NULL))`, `CHECK (status IN ('active','needs_reconnect'))`, `label` "1 to 60 characters", `display_name` "at most 200 characters", the event `kind` CHECK list, the two unique indexes and `(tenant, owner)`; re-runnable (`IF NOT EXISTS`); a header saying how an existing volume applies it
- [x] T018 Copy it to `postgres-init/50-connected-apps.sql`, add it to `deploy/shared/appdata-migrate.sh`, list the tables in the README's table list; make T012 pass
- [x] T019 Implement `packages/connections/src/connected_apps/migrate.py` (apply `sql/` in order over an injected connection) and wire `make connections-migrate`
- [x] T020 Implement `packages/connections/src/connected_apps/store.py`: fixed SQL with `%s` parameters, `tenant` in every `WHERE` and `INSERT`; `upsert_connection`, `get_for_owner`, `list_visible(tenant, principal)`, `choose_in_use`, `rename`, `mark_needs_reconnect`, `replace_credentials`, `delete`, `record_event`; make T010 and T011 pass
- [x] T021 [P] Implement `packages/connections/src/connected_apps/metrics.py` on the OpenTelemetry API: `connected_apps_connect_total{app,method,outcome}`, `connected_apps_refresh_total{app,outcome}`, `connected_apps_revoke_total{app,outcome}`, `connected_apps_tool_calls_total{app,tier,outcome}`, `connected_apps_tool_seconds{app}`
- [x] T022 Make `app/core/config.py` `Settings` inherit `ConnectedAppsSettings` beside `BillingSettings` (via `app/connections_integration/`, so `app/core` does not import the package directly if the boundary test forbids it; otherwise as billing does) and add every setting to `.env.example` with a one-line reason
- [x] T023 Create `app/connections_integration/__init__.py`: on import, `connected_apps.configure()` with the app's appdata pool (`app/platform/sql_store.py`), a Redis `FlowStore` (`SET EX`, `GETDEL`) and the settings; make T007 pass

**Checkpoint**: the package and its store exist, both boundaries are tested, and nothing is visible. PR 1 can merge.

---

## Phase 3: User Story 1 - Browse the apps and see what each can do (Priority: P1) 🎯 MVP start (PR 2)

**Goal**: the Apps page and an app's page, read-only, over the catalog.

**Independent Test**: with a test-only catalog app and no provider configured, `GET /v1/apps` and `GET /v1/apps/{id}` return what contracts/http-api.md says, and the web pages show cards, tools, descriptions, Tool IDs and kinds (quickstart V3).

### Tests for User Story 1

- [x] T024 [P] [US1] Write `packages/connections/tests/test_http_read.py` for `list_apps` and `app_detail`: counts for `all`/`connected`/`shared`; `q` (≤ 100) and `category` filters; an app not in `CONNECTED_APPS_ENABLED` is absent; an enabled app missing its client has `configured: false`; tools carry `tool_id`, `title`, `description`, `tier`, `asks_first` and `arguments`
- [x] T025 [P] [US1] Write `tests/adapters/inbound/api/test_apps_routes_read.py`: the routes need an identity (401 without one), map to the handlers, and 404 an unknown app id
- [x] T026 [P] [US1] Write `web/src/features/apps/apps.test.tsx` cases for the Apps page (tabs with counts, search keeps `?q=` in the URL, category filter, *Not set up* card) and the app page (header, *Read more*, tools search, expanding a row shows Description, Tool ID and the kind label *Reads* / *Changes* / *Sends*)

### Implementation for User Story 1

- [x] T027 [US1] Implement `list_apps` and `app_detail` in `packages/connections/src/connected_apps/http.py` as plain async functions returning dataclasses (research.md R11); make T024 pass
- [x] T028 [US1] Add logo assets under `packages/connections/src/connected_apps/assets/logos/` (local SVGs, licence noted in the package README) and `logo(app_id)` in `http.py`
- [x] T029 [US1] Create `app/connections_integration/http.py` (maps `SecurityCtx` to `Identity`; `can_manage_team` from `CONNECTORS_ADMINS`, everyone while it is empty) and `app/adapters/inbound/api/routers/apps.py` with `GET /v1/apps`, `GET /v1/apps/{app_id}`, `GET /v1/apps/{app_id}/logo`; register the router in `app/adapters/inbound/api/main.py`; tag `apps` in `app/adapters/inbound/api/openapi.py`; make T025 pass
- [x] T030 [US1] Add the three routes to `services/authlimit/routes.json` (`GET /v1/apps*` class `read`, the logo `public`) and route `/v1/apps*` in `deploy/shared/caddy/gateway.caddyfile`; run `make authlimit-test`
- [x] T031 [P] [US1] Add `bruno/apps/list-apps.bru`, `bruno/apps/app-detail.bru`, `bruno/apps/app-logo.bru`; run `make openapi`, then `make web-api`
- [x] T032 [P] [US1] Implement `web/src/features/apps/api.ts`, `queries.ts`, `index.ts` over the generated types
- [x] T033 [US1] Implement `web/src/features/apps/AppsPage.tsx` and `AppCard.tsx` (tabs All/Connected/Shared with counts, search, categories with counts on the right, card grid: logo, name, "*n* tools", "*n* Active" in green) following spec.md "Context", in the client's Tailwind tokens, light and dark
- [x] T034 [US1] Implement `web/src/features/apps/AppDetailPage.tsx` and `ToolsList.tsx` (back link, header with two-line description and *Read more*, Tools with "Search tools…", accordion rows showing Description, Tool ID, kind label and arguments); the Connect button is a disabled placeholder until US2
- [x] T035 [US1] Add the **Apps** entry to the client's navigation and routes (`/apps`, `/apps/:appId`) in `web/src/app/App.tsx`; add `features/apps` to `web/src/test/architecture.test.ts` as importing only `shared/`; make T026 pass

**Checkpoint**: Apps can be browsed. Real apps appear as their provider phases land.

---

## Phase 4: User Story 2 - Connect my own account (Priority: P1) (PR 3)

**Goal**: the OAuth and secret connect flows, end to end, against a fake provider.

**Independent Test**: a recorded OAuth provider in the test: start, callback with the right cookie, the connection is stored sealed and listed under **Yours**; a callback without the cookie stores nothing (quickstart V4, V5).

### Tests for User Story 2

- [x] T036 [P] [US2] Write `packages/connections/tests/test_flows_oauth.py`: `start_connect` returns an authorize URL with PKCE (`S256`), the app's scopes only and a random `state`, and a cookie value whose SHA-256 is in the flow record; `complete_connect` refuses an unknown, reused (`take` returns None the second time) or expired state, a missing or different cookie (`browser_mismatch`), a `return_to` that is not a local path (must start with `/` and not `//`), and a provider `error` (`denied`); success upserts by provider account id and marks the first connection of that app *in use*
- [x] T037 [P] [US2] Write `packages/connections/tests/test_flows_secret.py`: `connect_secret` checks the secret with the provider before saving; a refused secret stores nothing; the secret is at most 512 characters
- [x] T038 [P] [US2] Write `packages/connections/tests/test_no_credential_leaks.py`: seed known token shapes (Google `ya29.`, Slack `xoxp-`/`xoxb-`, a Telegram `123456:ABC…` bot token, a refresh token) through a full connect, then assert none appears in any handler's return value, any log record captured, or any raised error's text
- [x] T039 [P] [US2] Write `tests/adapters/inbound/api/test_apps_routes_connect.py`: `POST /v1/apps/{id}/connections` returns `authorize_url` and sets `ca_flow` with `HttpOnly; Secure; SameSite=Lax; Path=/v1/apps/oauth/; Max-Age=600`; `GET /v1/apps/oauth/callback` answers 303 to `return_to` with `connected=<id>` or `connect_error=<kind>` added to its fragment's query (`/#/apps/gmail?connected=gmail`) and clears the cookie; 409 for an unconfigured app

### Implementation for User Story 2

- [x] T040 [US2] Implement `packages/connections/src/connected_apps/providers/oauth.py`: one config per provider (authorize URL, token URL, revoke URL, extra params), authorize URL building with PKCE, code exchange, refresh and revoke over an injected `httpx` transport; every call has `CONNECTED_APPS_TIMEOUT_SECONDS`; errors map to a status class only, never a body
- [x] T041 [US2] Implement `packages/connections/src/connected_apps/flows.py`: `start_connect(identity, app_id, scope, return_to)`, `complete_connect(query, cookie)`, `connect_secret(identity, app_id, scope, secret, return_to)`; the flow record exactly as data-model.md "Waits briefly", under `ca:flow:<state>` for `CONNECTED_APPS_FLOW_TTL_SECONDS`; make T036 and T037 pass
- [x] T042 [US2] Implement `packages/connections/src/connected_apps/scrub.py` (every provider's token shapes) and apply it to logs and errors the package emits; make T038 pass
- [x] T043 [US2] Add the connect handlers to `http.py`, and `POST /v1/apps/{app_id}/connections` and `GET /v1/apps/oauth/callback` to `app/adapters/inbound/api/routers/apps.py`; make T039 pass
- [x] T044 [US2] Front door: `POST /v1/apps/{app_id}/connections` class `upload` and the callback `public` in `services/authlimit/routes.json`; a callback block with `import address_limit signin` in `deploy/shared/caddy/gateway.caddyfile`; `make authlimit-test`
- [x] T045 [P] [US2] Add `bruno/apps/connect.bru` and `bruno/apps/oauth-callback.bru`; `make openapi`, `make web-api`
- [x] T046 [US2] Implement `web/src/features/apps/ConnectButton.tsx` (split button: **Connect account**, menu **For you** / **For your team** with Composio's two sublines; **Connect New** once connected; navigates to `authorize_url`), the Telegram secret dialog (field label and help from the catalog), and `AccountsList.tsx` read-only (Yours/Team, name, *In use* in green, relative time, *Reconnect needed*); the app page reads `?connected=` / `?connect_error=` and says what happened in words; extend `apps.test.tsx`

**Checkpoint**: a person can connect an account of a test provider and see it.

---

## Phase 5: User Story 3 - The agent acts through my account, and asks before every change (Priority: P1) (PR 4)

**Goal**: catalog tools become agent tools that choose the account by code, run through the provider, and wait for approval when they write.

**Independent Test**: with a fake provider and a test app of one read and one outward tool: the read returns framed, bounded data; the outward call pauses with a card naming the account; approval runs it once; a replay of the same `tool_call_id` does not call the provider again (quickstart V6, with the fake).

### Tests for User Story 3

- [x] T047 [P] [US3] Write `packages/connections/tests/test_accounts.py`: the choice order of research.md R4 (personal *in use*, else team *in use*, else `not_connected`); a system-run identity sees team connections only; `needs_reconnect` on the chosen connection returns `needs_reconnect`, never the team's
- [x] T048 [P] [US3] Write `packages/connections/tests/test_runner.py`: refresh before expiry; refreshes for one connection serialized (two concurrent calls, one refresh); a refused refresh marks `needs_reconnect` and writes a `refresh_refused` event; the result is scrubbed then cut to `CONNECTED_APPS_RESULT_MAX_CHARS` (scrub before cut); a provider error becomes `provider_unavailable` or `provider_refused` with no body; a missing scope becomes `missing_scope`
- [x] T049 [P] [US3] Write `tests/connections/test_app_tools.py`: each `ToolSpec` becomes a `StructuredTool` named `tool_id.lower()` with the args model plus an injected `tool_call_id`; the tier is the catalog's in the domain's capabilities; writes go through `ctx_or_refuse`, `idempotent()` and `arun_with_timeout`; none is `auto_approvable`; a timeout surfaces as `MutatingToolTimedOutError`
- [x] T050 [P] [US3] Write `tests/agent/graph/test_connected_app_approval.py` (graph with fakes, as `tests/agent/graph/test_graph_integration.py`): an outward connected-app call pauses; the card's text comes from `describe(args, account_display_name)`; the pause records the connection id, owner and display name; approval runs the call once; if the connection changed before approval the call returns `account_changed`
- [x] T051 [P] [US3] Write `tests/agent/test_autonomous_never_connected_apps.py`: with autonomous mode on and every connected-app write named in `AUTO_APPROVE_TOOLS`, none is approved by the mode

### Implementation for User Story 3

- [x] T052 [US3] Implement `packages/connections/src/connected_apps/accounts.py` (R4) and `tokens.py` (sealed access-token cache, serialized refresh, rotated refresh token stored before use, `needs_reconnect`); make T047 pass
- [x] T053 [US3] Implement `packages/connections/src/connected_apps/runner.py`: `run(identity, tool_id, args, account, call_id)` dispatching to the app's provider module by Tool ID, then scrub, bound, frame as untrusted data; counts `connected_apps_tool_calls_total` and `connected_apps_tool_seconds`; make T048 pass. *Done with framing in the host's adapter (`frame_untrusted` is the host's), the package scrubs and bounds.*
- [x] T054 [US3] Create `app/ports/outbound/connected_apps.py` with `ToolSpec`, `AccountRef`, `Refusal` (kinds `not_connected`, `needs_reconnect`, `missing_scope`, `account_changed`, `provider_unavailable`, `provider_refused`), `ConnectedApps` and the `connected_apps` `Slot`, exactly as data-model.md; no import of the package
- [x] T055 [US3] Implement `app/connections_integration/adapter.py` (the port over the package) and bind it in `app/bootstrap.py::adapters()`; a fake in `tests/fakes/connected_apps.py` for `Slot.overriding`
- [x] T056 [US3] Implement `app/domains/shared/app_tools.py`: `app_tools(apps)` reads `connected_apps.get().tool_specs(apps)` and returns the tools, their `TOOL_CAPABILITIES` and their `ToolDisplay`s (`label` from the title; `describe` wraps the catalog's `describe` with the account chosen at pause); make T049 pass
- [x] T057 [US3] Add `apps: tuple[str, ...] = ()` to `AgentManifest` in `app/ports/outbound/domains.py`; `build_graph` adds `app_tools(manifest.apps)` to the domain's tools and capabilities in `app/agent/graph/build.py` (no other change to the builder). *Done differently: no `AgentManifest.apps`; a domain's plugin returns `app_tools(apps, policy)` itself, like `make_web_search_tool(policy)`, and `build_graph` finds connected-app tools by their metadata.*
- [x] T058 [US3] In `app/agent/graph/hitl.py`, when building the card for a connected-app call, ask the port which account it would use and record `{connection_id, owner, scope, display_name}` with the pause beside the call; at run time the tool refuses with `account_changed` if the chosen connection differs; check whether the pause payload is part of `State` and bump `STATE_SCHEMA_VERSION` in `app/agent/graph/state.py` if it is; make T050 and T051 pass. *Done in `agent` rather than `human_approval` (the gate is synchronous and runs again on a resume): `app/agent/graph/app_accounts.py`; `State.app_accounts` needs no version bump.*
- [x] T059 [US3] Create the `assistant` domain in `app/domains/assistant/` (`prompt.md`, `domain.py` with `apps = ()` until providers land, `display.py`, registry entry in `app/domains/registry.py`), following an existing small domain; run `make prompt-check ARGS="--out before.json"` for the empty baseline. *Moved to PR 7, with the first real provider: until then the domain would have no tool.*

**Checkpoint**: the agent can use a test app through a connected account, and every write waits for a person.

---

## Phase 6: User Story 4 - Connect on demand, from the conversation (Priority: P1) (PR 5)

**Goal**: a missing or broken connection shows a connect card in the conversation, and **Continue** resumes the task.

**Independent Test**: no connection, ask for the test app: the tool returns the fixed refusal object, the web client shows the card, connecting then **Continue** runs the tool (quickstart V7, with the fake).

### Tests for User Story 4

- [x] T060 [P] [US4] Write `tests/connections/test_refusal_shape.py`: `not_connected` and `needs_reconnect` produce exactly `{"connected_apps_refusal": {"kind", "app", "app_name", "message"}}` from contracts/http-api.md, with no provider call made
- [x] T061 [P] [US4] Add a recorded sequence with a `not_connected` result under `tests/contract/recordings/` (`make contract-record`) and check the Paperclip adapter's replay still passes (`cd integrations/paperclip && npm test`)
- [x] T062 [P] [US4] Write `web/src/features/apps/ConnectCard.test.tsx` and extend `web/src/features/chat/ui/turn.test.tsx`: a tool result carrying the refusal object renders the card (logo, name, **Connect** or **Reconnect**); **Continue** sends "I connected <app name>. Please continue." only on click; other refusal kinds render as text

### Implementation for User Story 4

- [x] T063 [US4] Make the tool return the refusal object for `not_connected` and `needs_reconnect` in `app/domains/shared/app_tools.py`; make T060 pass. *The refusal object itself landed in PR 4; this PR makes the two connect kinds reach the client as `tool_end.connect` (a client never sees result text), through a `ToolDisplay.connect` hook.*
- [x] T064 [US4] Implement `web/src/features/apps/ConnectCard.tsx` and `ConnectedLanding.tsx` (`#/apps/connected`: "Connected. You can close this tab."); the card starts the connect flow with `return_to=/#/apps/connected` in a new tab
- [x] T065 [US4] Render the card from the chat transcript where tool results are shown (`web/src/features/chat/ui/Steps.tsx` or `AssistantMessage.tsx`), and add the edge `chat → apps` to `web/src/test/architecture.test.ts`; make T062 pass

**Checkpoint**: on-demand connection works end to end with the fake provider.

---

## Phase 7: User Story 7 - Approvals stay with the account's owner (Priority: P1) (PR 6)

**Goal**: in a shared conversation, only a personal connection's owner can approve a call that would use it. Lands before the first real provider.

**Independent Test**: a shared conversation, a paused call on Lan's personal connection: Bao (approver) gets 403 and nothing runs; Lan can approve; a call on a team connection is approvable by the conversation's approvers (quickstart V8).

### Tests for User Story 7

- [x] T066 [P] [US7] Write `tests/adapters/inbound/api/test_resume_personal_connection.py`: the 403, the owner's approval, the team-connection case, and that a rejection by a non-owner is refused too (a decision either way is the owner's)
- [x] T067 [P] [US7] Extend `web/src/features/chat/ui/` tests for `ApprovalCard.tsx`: a card for someone else's personal account is read-only for a non-owner and says who can approve it

### Implementation for User Story 7

- [x] T068 [US7] In the resume path (`app/adapters/inbound/api/routers/chat.py`, and `app/core/session_access.py` if the decision belongs there), refuse a decision on a pause that holds a personal-connection call unless the decider is that connection's owner; log and count the refusal; make T066 pass
- [x] T069 [US7] Expose `approvable_by` on the pause payload for connected-app calls and make `ApprovalCard.tsx` honour it; make T067 pass; confirm the CLI, Telegram and Slack approval paths go through the same resume check (they are clients of `/chat/resume`) and add one test per channel that the refusal text reaches the person

*As built*: the rule is asked twice, by the API (403 `approval_owner_only`) and by the worker (`astream_events_resume`). A client is told `approvable_by: {accounts, you}`, never the person's id. Cancelling stays with the conversation's approvers: it runs nothing. A team account approved by a teammate who has their own runs on the team's (`accounts.recorded`); before this it was refused as `account_changed`. docs/ACCESS_PATTERNS.md 205.

**Checkpoint**: P1 stories done with a fake provider; safe to connect real ones.

---

## Phase 8: Gmail and Google Calendar (US2 + US3 for real providers) (PR 7) 🎯 MVP complete

**Goal**: the first real apps. Before starting, read Google's current documentation for every **(verify)** in research.md R8 and R9 and correct research.md.

**Independent Test**: recorded Google responses in the package tests; then quickstart V4, V6 and the Gmail and Calendar rows of quickstart section 4 against real Google.

### Tests

- [x] T070 [P] [US3] Write `packages/connections/tests/providers/test_google_oauth.py`: authorize URL with `access_type=offline`, without `include_granted_scopes` (research.md R9), the app's scopes only; code exchange; refresh; revoke at Google's revoke endpoint; the account id is the token's `sub` and the name the email
- [x] T071 [P] [US3] Write `packages/connections/tests/providers/test_gmail.py` for the six Gmail tools of data-model.md: search (`query` ≤ 500, `max_results` 1 to 25), get, create draft and send with the call's key in a header and the look-before-write check (R8), reply, label; bodies cut and scrubbed
- [x] T072 [P] [US3] Write `packages/connections/tests/providers/test_gcal.py` for the five Calendar tools: list (`start`/`end` "≤ 62 days apart"), free time (`duration_minutes` 15 to 480), create with the event `id` from `uuid5(tool_call_id)` in base32hex and a duplicate insert treated as success, update, cancel

### Implementation

- [x] T073 [US3] Add the Google provider config to `packages/connections/src/connected_apps/providers/oauth.py` and `GOOGLE_OAUTH_CLIENT_ID`/`SECRET` handling; make T070 pass
- [x] T074 [P] [US3] Implement `packages/connections/src/connected_apps/catalog/gmail.py` (six tools, args exactly as data-model.md "The first catalog", descriptions written for a person and the model) and `providers/google/gmail.py`; make T071 pass
- [x] T075 [P] [US3] Implement `packages/connections/src/connected_apps/catalog/googlecalendar.py` (five tools) and `providers/google/calendar.py`; make T072 pass
- [x] T076 [US3] Add Gmail and Google Calendar logos; set `apps = ("gmail", "googlecalendar")` in `app/domains/assistant/domain.py`; run `make prompt-check ARGS="--compare before.json"` and `make probe-tools` and record the result in the PR
- [x] T077 [US3] Run the Gmail and Calendar rows of `packages/connections/specs/038-connected-apps/quickstart.md` section 4 against real Google, fill the rows, and say in the PR what was not run

*As built (PR 7)*: T076 is open for its last half. The logos and the apps are in; `make prompt-check` and `make probe-tools` were **not** run (they need the running stack and spend a hosted model's quota), and the assistant's cases are in `scripts/checks/prompt_behaviour.yaml` for whoever does. T077 is open: nothing has met the real Google. The MVP is complete when both are done. What differs from the design, and why: research.md R8 and R9, data-model.md "The first catalog", docs/TOOL_PATTERNS.md 206. Found on the way: the web client's approval card showed only the account of a connected-app write, never what it would do (since PR 4), and no compose file passed the connected-apps settings to a container, so the feature could not be switched on there.

*Done after PR 11 (2026-12-27)*: the assistant's cases ran on the hosted `chat` model and both rows were run against real Google; what was found and fixed is docs/TOOL_PATTERNS.md 211, and what is still open is in the quickstart, section 4. `make probe-tools` asks with Ecorp's tools only, so it says nothing about this domain; the checker, which sends the assistant's 29 tools, is the measurement.

**Checkpoint (MVP)**: a person connects Gmail and Calendar and the agent reads and, with approval, writes through them.

---

## Phase 9: User Story 5 - Manage my accounts (Priority: P2) (PR 8)

**Goal**: rename, choose, reconnect, disconnect (with revoke).

**Independent Test**: each action changes exactly one row of the caller's; disconnect calls revoke; another person's or tenant's id is 404 (quickstart and spec US5 scenarios).

### Tests for User Story 5

- [x] T078 [P] [US5] Write `packages/connections/tests/test_http_manage.py`: `label` "1 to 60 characters", trimmed; `in_use: true` moves the flag and `in_use: false` is refused; reconnect replaces credentials on the same row (no new row); disconnect revokes, deletes credentials even when revoke fails, returns `revoked_at_provider` true/false/null, and writes `disconnected` or `revoke_failed`; another owner's or tenant's id is 404; a Google account another connected app still uses is **not** revoked (revoking removes every scope of the project, research.md R9), and the answer says so
- [x] T079 [P] [US5] Write `tests/adapters/inbound/api/test_apps_routes_manage.py` for `PATCH`, `DELETE` and `POST .../reconnect`
- [x] T080 [P] [US5] Extend `web/src/features/apps/apps.test.tsx`: pencil rename, "⋯" menu (**Use this one**, **Reconnect**, **Disconnect** in red), the disconnect confirmation naming the app and account

### Implementation for User Story 5

- [x] T081 [US5] Implement `rename`, `choose`, `reconnect`, `disconnect` in `packages/connections/src/connected_apps/http.py` and the revoke dispatch in `providers/oauth.py`; make T078 pass
- [x] T082 [US5] Add `PATCH /v1/apps/connections/{connection_id}`, `DELETE /v1/apps/connections/{connection_id}`, `POST /v1/apps/connections/{connection_id}/reconnect` to the router, all `upload` in `services/authlimit/routes.json`, Bruno requests, `make openapi`, `make web-api`; make T079 pass
- [x] T083 [US5] Make `AccountsList.tsx` editable (rename, menu, confirmation); make T080 pass

*As built (PR 8)*: the actions are in `manage.py` (`flows.py` for the reconnect), not `http.py`, which already held the catalog. Decided while building: access is withdrawn **before** the row is deleted, so a crash between the two leaves something that says "reconnect" instead of access nobody here remembers; a reconnect signed in to another account changes nothing (`other_account`); disconnecting the account in use hands over to the person's next one, or the agent would fall through to the team's; a name loses invisible characters, since the approval card shows it. **Known gap**: the check that a Google account is still used looks inside the tenant only (Principle I), so the same Google account connected in two tenants of one deployment loses both when one is disconnected.

---

## Phase 10: User Story 6 - Team connections (Priority: P2) (PR 9)

**Goal**: admins connect for the team; teammates without their own use it; apps can restrict scope.

**Independent Test**: admin creates a team connection; teammate without a personal one gets it; teammate with one gets theirs; non-admin gets 403; Slack-bot-style app refuses `personal` (409).

### Tests for User Story 6

- [x] T084 [P] [US6] Write `packages/connections/tests/test_team.py`: create, rename, choose and remove a team connection need `can_manage_team`; `scopes_allowed` refuses the other scope with 409; a team connection is listed under `team` for every member; the approval card text says "the team's account"
- [x] T085 [P] [US6] Extend `web/src/features/apps/apps.test.tsx`: **For your team** disabled with its reason for a non-admin; **+ Share** under Team for an admin; an app limited to team has no **For you**

### Implementation for User Story 6

- [x] T086 [US6] Enforce `can_manage_team` and `scopes_allowed` in `flows.py` and `http.py`; make T084 pass
- [x] T087 [US6] Wire the team UI in `ConnectButton.tsx` and `AccountsList.tsx`; make T085 pass

*As built (PR 9)*: the server's rules (T086) were already enforced by PRs 3 and 8; `test_team.py` holds them. New: an approval card says "the team's account support@example.com", the page has **+ Share**, and an app limited to the team offers no **For you**. Found and fixed: the connect card in a conversation always started a *personal* connect, so a team-only app could not be connected from it, and **Reconnect** added a second account instead of repairing the one that broke.

---

## Phase 11: Google Drive, Sheets and Docs (US3) (PR 10)

**Goal**: three more Google apps. Read the current scope classification first and correct research.md R9.

- [x] T088 [P] [US3] Write `packages/connections/tests/providers/test_gdrive.py`, `test_gsheets.py`, `test_gdocs.py` for the tools in data-model.md, including Drive's `appProperties.ca_call` search-before-create (R8), Sheets append's first-layer-only behaviour, and the text export bound
- [x] T089 [P] [US3] Implement `catalog/googledrive.py` and `providers/google/drive.py` (five tools; `role` enum reader/commenter/writer)
- [x] T090 [P] [US3] Implement `catalog/googlesheets.py` and `providers/google/sheets.py` (four tools; `rows` "≤ 500 rows × 50 cells, each ≤ 5,000")
- [x] T091 [P] [US3] Implement `catalog/googledocs.py` and `providers/google/docs.py` (three tools; append `text` ≤ 50,000)
- [x] T092 [US3] Logos; add the three apps to `app/domains/assistant/domain.py`; `make prompt-check`, `make probe-tools` with the larger tool set and record the result (research.md R10); run their quickstart rows against real Google

*As built (PR 10)*: T092 is open for its second half. The logos and the apps are in, and the assistant's cases are in `scripts/checks/prompt_behaviour.yaml`; `make prompt-check` and `make probe-tools` were **not** run (the running stack and a hosted model's quota), and nothing has met the real Google. What was measured: the assistant now sends 24 tools in 18,225 characters of schema, less than finance's 21 tools (20,467). What differs from the design, and why: data-model.md "The first catalog", research.md R8 and R9, docs/TOOL_PATTERNS.md 209. *Done after PR 11 (2026-12-27)*: the three rows were run against real Google (docs/TOOL_PATTERNS.md 211).

---

## Phase 12: Notion (US3) (PR 11)

- [x] T093 [P] [US3] Read Notion's current OAuth documentation (token expiry, refresh, revoke) and correct research.md R13; write `packages/connections/tests/providers/test_notion.py` for the five tools and the OAuth exchange
- [x] T094 [US3] Implement the Notion provider config, `catalog/notion.py` and `providers/notion.py` (`kind` enum page/database/any; content "Markdown subset, ≤ 50,000"); disconnect says to remove the integration in Notion if there is no revoke endpoint
- [x] T095 [US3] Add `packages/connections/src/connected_apps/assets/logos/notion.svg`; add `"notion"` to `apps` in `app/domains/assistant/domain.py`; run its row of `packages/connections/specs/038-connected-apps/quickstart.md`

*As built (PR 11)*: T095 is open for its last part: the logo and the app are in, and nothing has met the real Notion. `make prompt-check` and `make probe-tools` were **not** run; the assistant now sends 29 tools in 21,395 characters of schema, 5% over finance, so R10's measurement on a model is due before a sixth provider. Notion has a revoke endpoint, so disconnect uses it. What the documentation changed, and why: research.md R8 and R13, data-model.md "The first catalog", docs/TOOL_PATTERNS.md 210. *Since then (2026-12-27)*: the assistant's cases ran on the hosted `chat` model with all 29 tools (research.md R10). Notion was run against the real provider the same day (docs/TOOL_PATTERNS.md 212).

---

## Phase 13: Slack as the person, and the Slack bot (US3, US6) (PR 12)

- [x] T096 [P] [US3] Read Slack's current OAuth v2 documentation (user vs bot tokens, rotation) and correct research.md R13; write `packages/connections/tests/providers/test_slack.py` for both apps: user token from `authed_user`, bot token and workspace id, `auth.revoke`, text ≤ 4,000, model-written text escaped (`& < >`) as CHANNEL_PATTERNS 138 does
- [x] T097 [US3] Implement the Slack provider config (`user_scopes` for `slack`), `catalog/slack.py` (`scopes_allowed = {"personal"}`), `catalog/slackbot.py` (`scopes_allowed = {"team"}`), `providers/slack.py`
- [x] T098 [US3] Logos; add both to the assistant domain; run their quickstart rows; note in `packages/connections/README.md` how these differ from specs/029 and specs/030

*As built (PR 12)*: T098 is open for its live check: the logos, the apps and the note are in, and nothing has met the real Slack (it needs a Slack app the operator registers). The six tools were measured on the hosted model first (research.md R10). Decided while building: the conversation's name is on the card and checked; the bot asks for public channels only, because everyone in the tenant reads through it; the person's messages are found by search, not by paging a channel. Found and fixed in the shared code: `oauth.revoke` took any HTTP 200 for "withdrawn". docs/TOOL_PATTERNS.md 213.

*Live check (2026-12-28)*: all six tools ran against a real workspace, which closes T098. It found three faults, fixed in the pull request after PR 13: a reply to a missing message went to the whole channel, one direct message was listed by its raw id, and the card of a reply gave the time only to the minute (quickstart.md section 4).

---

## Phase 14: Telegram, by bot token (US2, US3) (PR 13)

- [x] T099 [P] [US3] Write `packages/connections/tests/providers/test_telegram.py`: `getMe` checks the pasted token and names the connection `@<username>`; send (`text` ≤ 4,096, `silent`); a "bot can't initiate conversation" error becomes a clear refusal; no revoke (disconnect says the token stays valid until revoked in BotFather)
- [x] T100 [US3] Implement `catalog/telegram.py` (`SecretMethod`) and `providers/telegram.py`; add the Telegram bot-token shape to `scrub.py` and to `app/core/scrubbing.py`'s patterns (edge case: a token pasted into the chat)
- [x] T101 [US3] Add `packages/connections/src/connected_apps/assets/logos/telegram.svg`; add `"telegram"` to `apps` in `app/domains/assistant/domain.py`; run its row of `packages/connections/specs/038-connected-apps/quickstart.md`

*As built (PR 13)*: T101 is open for its live check: the logo and the app are in, and nothing has met the real Telegram. T100's edge case was larger than written: no secret was redacted from what a person types, so that is new, in the API's request model. docs/TOOL_PATTERNS.md 214.

*Live check (2026-12-28)*: all three tools ran against the real Telegram, which closes T101. It found no fault in them, and one in the approval of every app: a write with no account connected still asked the person (quickstart.md section 4, docs/TOOL_PATTERNS.md 215).

---

## Phase 15: X (US3) (PR 14)

- [ ] T102 [P] [US3] Read X's current OAuth 2.0 and access-tier documentation and correct research.md R13 and quickstart section 2; write `packages/connections/tests/providers/test_x.py`: PKCE, `offline.access` refresh, revoke, `text` ≤ 280 refused (not cut) when longer
- [ ] T103 [US3] Implement the X provider config, `catalog/x.py` (`scopes_allowed = {"personal"}`), `providers/x.py`
- [ ] T104 [US3] Add `packages/connections/src/connected_apps/assets/logos/x.svg`; add `"x"` to `apps` in `app/domains/assistant/domain.py`; run its row of `packages/connections/specs/038-connected-apps/quickstart.md` (or record that the access tier was not available)

---

## Phase 16: Facebook Pages (US2, US3) (PR 15)

- [x] T105 [P] [US3] Read Facebook's current Login and Pages documentation and correct research.md R13; write `packages/connections/tests/providers/test_facebook.py`: login, long-lived user token, Page list, the chosen Page's token stored, `DELETE /me/permissions` on disconnect, `link` https only
- [x] T106 [US2] Add the Page choice step after the callback: `complete_connect` returns `choose_page` with the person's Pages, and `POST /v1/apps/facebook/pages` (class `upload`) finishes the connection; route, Bruno, OpenAPI; a page in `web/src/features/apps/` to pick the Page
- [x] T107 [US3] Implement `catalog/facebook.py` and `providers/facebook.py` (three tools; `message` ≤ 10,000)
- [x] T108 [US3] Add `packages/connections/src/connected_apps/assets/logos/facebook.svg`; add `"facebook"` to `apps` in `app/domains/assistant/domain.py`; run its row of `packages/connections/specs/038-connected-apps/quickstart.md`

*As built (PR 15)*: T108's live check was run on 2026-12-29 (quickstart.md section 4). T106's route is `/v1/apps/{app_id}/choices/{choice}` (a GET that lists, a POST that picks), for any app whose sign-in gives several accounts, and it is skipped when there is only one. T105's `DELETE /me/permissions` is `/{user}/permissions` with the app's token, so the person's token is not kept. docs/TOOL_PATTERNS.md 219.

- [x] T124 [US3] Pictures, or a video, from Google Drive in a Page's post: `Source` and `timeout_seconds` on `ToolDefinition`, `CARRYING_RUNNERS`, `providers/facebook_media.py`, `FB_PUBLISH_PAGE_PHOTOS`, `FB_PUBLISH_PAGE_VIDEO` (docs/TOOL_PATTERNS.md 220)
- [x] T125 [US3] Run T124 against the real Drive and Facebook, and fill its row in quickstart.md section 4

---

## Phase 17: Polish & cross-cutting concerns (PR 16)

- [ ] T109 [P] Add `ConnectedAppsRefreshFailing` and `ConnectedAppsProviderErrors` to `packages/connections/observability/alerts.yml`, copy them into `observability/prometheus/alerts.yml`, and extend `tests/core/test_alert_rules.py` (and a copies test) so the two stay equal and every metric they name exists
- [ ] T110 [P] Write `packages/connections/docs/PATTERNS.md` (own numbers: the browser-bound state, scrub before cut, the account chosen at pause, first-layer-only writes), `docs/RUNBOOK.md` (keys and rotation, a provider's app review, a connection stuck in `needs_reconnect`) and `docs/boundary.md`
- [ ] T111 [P] Add the app-side patterns from 205 on to `docs/TOOL_PATTERNS.md` (catalog tools through a port) and `docs/ACCESS_PATTERNS.md` (owner-only approval for a personal connection), and update `docs/README.md`'s number map and "next free number"
- [ ] T112 [P] Update `CLAUDE.md` ("Where things live": `packages/connections/`, `app/connections_integration/`; the spec list) and `docs/ARCHITECTURE.md` (the second self-contained package and its port)
- [ ] T113 Propose the constitution PATCH of research.md R2 through `/speckit-constitution`, as its own PR
- [ ] T114 Add a Playwright path under `tests/live/` (run by `make test-live`) with a fake OAuth server: browse, connect, a read in the assistant domain, an approved write, disconnect
- [ ] T115 Run quickstart V1 to V9 end to end and fill every row of quickstart section 4 that was run; list the rows that were not, in the PR and in `packages/connections/README.md`

---

## Phase 18: Google over its MCP servers, Gmail first (US3) (PR 17)

**Goal**: the transport the Google apps need from 2027-02-01 (research.md R16), off by default. Before X and Facebook, because it has a date.

- [x] T116 [US3] Record the decision, the dates and what is lost in research.md R16
- [x] T117 [P] [US3] Write `packages/connections/tests/providers/test_gmail_mcp.py` against the servers' own schemas: the request, JSON and event-stream answers, Google's question, an administrator's block, a server not enabled, and which failures leave a write's outcome unknown
- [x] T118 [US3] Implement `providers/google/mcp.py` (one call) and `providers/google/gmail_mcp.py` (search, read, draft, label), chosen by `CONNECTED_APPS_GOOGLE_MCP`
- [x] T119 [US3] Run the tools against the real servers (quickstart.md section 1 has what to set up first) and correct R16

---

## Phase 19: Google's own question, and the rest of its apps (US3) (before 2027-02-01)

- [ ] T120 [US3] Show Google's question: a second pause that carries its words and choices, answered only by whoever may answer the approval, then the same call again with `requestState` and the choice made. Nothing is ever chosen for the person
- [ ] T121 [US3] Move what is left on REST (Gmail send and reply, events with guests, cancelling, sharing a file, adding rows, changing cells), with an answer for the second-send guard that R16 loses
- [x] T122 [P] [US3] Calendar, Drive, Sheets and Docs over their servers (`calendar_mcp.py`, `drive_mcp.py`, `docs_mcp.py`, `sheets_mcp.py`), with each one's losses added to R16; T119's run covers them too (PR 18)
- [ ] T123 [US3] Make MCP the default for the Google apps, and say in the runbook who may stay on REST

---

## Dependencies & Execution Order

### Phase dependencies

- **Phase 1 → Phase 2**: setup, then the foundation (one PR).
- **Phase 2** blocks everything else.
- **US1 (Phase 3)** needs Phase 2.
- **US2 (Phase 4)** needs US1's router and page (it adds to them).
- **US3 (Phase 5)** needs US2 (a connection to use). Its tool and graph work can start beside US2 against the fake port.
- **US4 (Phase 6)** needs US3.
- **US7 (Phase 7)** needs US3. It must merge before Phase 8.
- **Phase 8 (Gmail, Calendar)** needs US2, US3 and US7.
- **US5 (Phase 9)** and **US6 (Phase 10)** need US2; they are independent of each other and of the providers.
- **Phases 11 to 16** each need Phase 8's Google config (Phase 11 only) or US3 (the rest). **Phase 13 (Slack) needs US6** because the Slack bot is team only. Phases 11, 12, 14, 15 and 16 are independent of each other.
- **Phases 18 and 19** before Phases 15 and 16: Google closes its REST APIs to agents on 2027-02-01.
- **Phase 17** after the providers it documents; T109 and T113 can land any time after Phase 5.

### User story dependencies

- US1 → US2 → US3 → {US4, US7} → providers. US5 and US6 hang off US2. Each story's Independent Test runs with the fake provider, so each is testable before any real provider exists.

### Within each phase

- Tests first, seen failing; then the package (types, store, flows, runner), then the host (port, adapter, router), then the web client.
- `make lint typecheck test` and `make test-connections-package` green before the PR; `make test-integration` for phases that touch SQL or Redis (2, 4, 5, 9, 10).

### Parallel opportunities

- Phase 2: T006 to T012 (tests) in parallel; T013 to T016 and T021 in parallel.
- US1: T024 to T026 in parallel; T031 and T032 beside the backend.
- US2: T036 to T039 in parallel.
- US3: T047 to T051 in parallel.
- Provider phases: within each, the per-app catalog and provider files are [P]; Phases 11, 12, 14, 15, 16 can be built at the same time by different people.

## Parallel Example: User Story 3

```bash
# Tests together (different files):
Task: "T047 test_accounts.py"   Task: "T048 test_runner.py"   Task: "T049 test_app_tools.py"
Task: "T050 test_connected_app_approval.py"   Task: "T051 test_autonomous_never_connected_apps.py"
# Then the package and the host side in parallel:
Task: "T052 accounts.py + tokens.py"   Task: "T054 the port"
```

## Implementation Strategy

### MVP first

1. Phases 1 and 2 (PR 1), then US1 (PR 2), US2 (PR 3), US3 (PR 4), US4 (PR 5), US7 (PR 6).
2. Phase 8 (PR 7): Gmail and Calendar against real Google. **Stop and validate**: quickstart V3 to V8 and the two live rows.
3. That is the MVP: a person connects their own Google account, the agent reads and writes with approval, and connects on demand.

### Incremental delivery

- Then US5 and US6 (PRs 8 and 9), and one provider phase at a time (PRs 10 to 15), each with its live row filled or its gap stated.
- Polish (PR 16) closes the docs, the alerts and the live checks.

### Size

Each phase is planned under the repository's limit (about 400 hand-written lines, at most 1,000). Phases 3 to 5 are the largest. If one runs past 1,000, split it at its test/implementation boundary or by package versus host, and say so in the PR.

## Notes

- [P] tasks touch different files and depend on nothing unfinished.
- Every **(verify)** in research.md is closed by the first task that touches that provider (T070, T088, T093, T096, T102, T105).
- Every new `mutating`/`outward` tool follows `.claude/rules/side-effect-tools.md`; the catalog test (T009) and the tool tests (T049) hold the parts that can be checked mechanically.
- Commit after each task or logical group; open each PR to `main`; report its CI before calling it done.
