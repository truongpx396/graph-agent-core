# Implementation Plan: Connected apps

**Branch**: `feat/connected-apps` (this plan; each delivery phase below is its own branch and PR) | **Date**: 2026-12-25 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/038-connected-apps/spec.md`. Phase 0: [research.md](research.md). Phase 1: [data-model.md](data-model.md), [contracts/http-api.md](contracts/http-api.md), [quickstart.md](quickstart.md). Phase 2: [tasks.md](tasks.md) (`/speckit-tasks`).

## Summary

A person opens **Apps**, connects their own Gmail, Drive, Sheets, Docs, Calendar, Notion, Slack, X or Facebook Page through the provider's OAuth consent (or pastes a Telegram bot token), and the agent gets a small, typed tool set for each app that acts through that account. Every write waits for the person's approval, and the card names the app, the account and the effect. A team admin can connect an account for the whole tenant. When a needed app is not connected, the conversation shows a card to connect it right there.

It is built as a self-contained package, `packages/connections/` (import name `connected_apps`), on the model of `packages/billing/`. The package holds the catalog, the OAuth and secret connect flows, the Fernet vault, the Postgres store, the provider calls and its metrics, and imports nothing from `app/`. The agent app meets it in two places only: `app/connections_integration/` (wiring, the HTTP router's calls) and the `connected_apps` port the tools use. A test on each side fails the build if either boundary breaks. The web client gets one feature module, `web/src/features/apps/`, laid out like Composio's dashboard.

## Technical Context

**Language/Version**: Python 3.13 for the app; the package declares `requires-python >= 3.11` like billing. TypeScript (React, Vite, Tailwind, TanStack Query) for the web feature.

**Primary Dependencies**: package core: `httpx`, `pydantic`, `pydantic-settings`, `psycopg[binary,pool]`, `cryptography`, `opentelemetry-api`; all already in the app's lock file, so no new dependency for the app. No provider SDK (each provider is a handful of REST calls; an SDK would add a dependency per app and hide the request Principle IV needs to control).

**Storage**: Postgres `appdata`: `ca_connections`, `ca_connection_events` (data-model.md). Redis for pending connect flows (10 minutes, `GETDEL`).

**Testing**: the package's own hermetic suite (`packages/connections/tests/`, `make test-connections-package`), with recorded providers on `httpx.MockTransport`; the app's hermetic suite for the seam, the tools and the routes; `make test-integration` for the store on a real Postgres and the flow store on a real Redis; web tests (Vitest) and one Playwright path in `make test-live` with a fake OAuth provider. Real providers are a manual, recorded checklist (quickstart.md), never CI.

**Target Platform**: the existing API and agent workers (Linux containers); the web client.

**Project Type**: a library package inside the monorepo, plus host wiring, plus a web feature.

**Performance Goals**: a connected-app read tool answers within the provider's latency plus 200 ms of ours (token unseal, maybe a refresh); the Apps page loads in one request.

**Constraints**: offline core unchanged: with no app enabled nothing is called and no tool is bound. Credentials sealed at rest and never in any output. Tool results bounded (`CONNECTED_APPS_RESULT_MAX_CHARS`) and framed as untrusted.

**Scale/Scope**: 11 apps, 43 tools (data-model.md), two connect methods, personal and team scope.

## Constitution Check

*GATE: must pass before Phase 0 research. Re-checked after Phase 1 design: see "Post-design re-check" at the end of this section.*

- **I. Fail-closed tenant isolation.** Every statement in the package's store filters on `tenant`, and on `owner` for a personal connection (`WHERE tenant = %s AND (owner = %s OR scope = 'team')`), in the SQL, never after. `ca_connection_events` carries its own `tenant`. The identity comes from the host's verified `SecurityCtx` (tools) or the front door's identity (routes), never from a tool argument, a callback query string or a provider response. A callback's tenant and person come from the flow record, which was written by an authenticated request and is bound to the browser (research.md R5). Another person's or tenant's connection id answers 404. A missing identity refuses.
- **II. Mandatory human approval (non-negotiable).** Every catalog tool has a tier; 24 of the 43 are `mutating` or `outward` and go through `human_approval` like any tool. None is listed `auto_approvable`: they all write outside the deployment, which the `auto_approvable` rule excludes. A refusal result (`not_connected`) starts nothing. The connect card's **Continue** sends a message only on a click (constitution, "Web client"). The approval card names the account (FR-044), and a call that uses a personal connection can be approved only by its owner, also in a shared conversation (FR-045, research.md R15). That rule only removes approvers; it never adds one. A system run uses team connections only and still waits for an approver.
- **III. Fixed, typed tools.** Each tool is a reviewed catalog entry with a Pydantic args model: bounded strings, closed enums, no `dict` or `Any` (a catalog test holds it). Tools are made from the catalog in code at graph build, not by the model; there is no generic "call any tool" tool (research.md R3). The account, the tenant and every target identity a write creates (a Calendar event id, a Drive `appProperties` key, a Gmail `Message-ID`) are derived by code. The provider's broad API is wrapped behind 3 to 6 tools per app; the raw catalog is never handed to the model.
- **IV. Exactly-once side effects (non-negotiable).** Every write tool is wrapped in `idempotent()` keyed by the provider's `tool_call_id`. The target-side layer is in research.md R8, per write: a real key for Calendar, Drive, Sheets and Docs create, and Gmail; naturally idempotent updates; and **first layer only** for Sheets append, Docs append, Notion, Slack, Telegram, X and Facebook, which offer no key. Those are disclosed in the catalog (`idempotency="first_layer_only"`), in the package's PATTERNS.md and in the tool's description to the agent ("if this times out, check with … before trying again"). A timeout is `MutatingToolTimedOutError`; nothing retries a write; only "never landed" errors (connect refused, DNS) may be retried, by the provider client, for reads only.
- **V. Bounded, observable failure.** Every provider call has a timeout. Failure policy per path: a read returns `provider_unavailable`; a write timeout is surfaced, not retried; a refused refresh marks `needs_reconnect` and counts; a store failure is an error to the caller (a connection is not best effort); a revoke failure is a count and an audit event, and the local credentials are deleted all the same. Metrics (package-owned, OpenTelemetry API): `connected_apps_connect_total{app,method,outcome}`, `connected_apps_refresh_total{app,outcome}`, `connected_apps_revoke_total{app,outcome}`, `connected_apps_tool_calls_total{app,tier,outcome}`, `connected_apps_tool_seconds{app}`. Alerts in `observability/prometheus/alerts.yml` (copied from the package's rules file and held equal by a test, as billing's are): `ConnectedAppsRefreshFailing` (refused or errored refreshes above 20% for 15 minutes for one app), `ConnectedAppsProviderErrors` (`provider_unavailable` above 10% for 10 minutes).
- **VI. Untrusted content is data.** Everything a provider returns (an email body, a page, a channel's messages) is scrubbed, cut to the bound and framed as untrusted data, the way MCP results and retrieved documents are. The approval card's text comes from `describe(args, account)` over escaped arguments. Provider error bodies never reach the model, the person or a log; only a status class does. The OAuth `return_to` is checked to be a local path, twice.
- **VII. Test discipline.** Hermetic package suite with recorded providers; the app's hermetic suite for the seam; `make test-integration` cases for the store (tenant filter, the two unique indexes, concurrent refresh) and the flow store (`GETDEL` single use); a Playwright path with a fake OAuth server in `make test-live`. Real providers are checked by hand and recorded in quickstart.md, never in CI.
- **VIII. Why-first docs, honest gaps.** The package carries `README.md`, `docs/PATTERNS.md` (its own numbers, as billing's), `docs/RUNBOOK.md` (keys, rotation, a provider's app review). The app's side gets new patterns in `docs/TOOL_PATTERNS.md` and `docs/ACCESS_PATTERNS.md` from 205 on. Every first-layer-only write and every (verify) in research.md stays listed until closed.
- **Self-contained packages.** Import rules, injection, own settings, own metrics, own schema and both boundary tests as billing; research.md R2 explains how tools reach the package without the tool modules importing it, and the follow-up constitution PATCH.
- **Web client.** Types generated from `openapi.json`; no third-party asset at run time (logos are local SVGs served by the API); the client decides nothing about identity or approval; the feature module boundary is added to `web/src/test/architecture.test.ts`.
- **Front door.** Every route listed in `services/authlimit/routes.json` with its class; the callback and the logo are the only public ones, the callback is charged per address.

**Result before Phase 0**: passes, with one item in Complexity Tracking.

**Post-design re-check** (after data-model.md and the contract): still passes.
- I: the two unique indexes and every query in the contract carry `tenant`, and `owner` for personal rows; the callback takes tenant and person from the flow record only (data-model.md, "Waits briefly").
- II: the port's `ToolSpec` carries the catalog tier and nothing can lower it; the contract has no endpoint that approves, and `Continue` is a person's message.
- III: every args model in the first catalog is bounded and closed (data-model.md, "The first catalog"); `AccountRef` is chosen by code and is not in any args model.
- IV: each of the 24 writes has an `idempotency` value matching research.md R8; the seven "first layer only" kinds are disclosed.
- V and VI: the contract's errors carry kinds, never provider bodies; tool results are scrubbed then bounded.
- No new violation; Complexity Tracking unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/038-connected-apps/
├── spec.md               # /speckit-specify
├── checklists/
│   └── requirements.md   # /speckit-specify's quality check
├── plan.md               # this file (/speckit-plan)
├── research.md           # Phase 0
├── data-model.md         # Phase 1
├── quickstart.md         # Phase 1
├── contracts/
│   └── http-api.md       # Phase 1
└── tasks.md              # Phase 2 (/speckit-tasks)
```

When delivery PR 1 creates `packages/connections/`, this directory moves to `packages/connections/specs/038-connected-apps/`, and a one-file pointer stays here so Spec Kit still counts 038 as taken. This is what billing's 010 to 013 did, and it means the docs travel with the package when it is lifted out.

### Source code

```text
packages/connections/                      # NEW: self-contained, imports nothing from app/
├── pyproject.toml                         # name "connected-apps", dependencies = what the core imports
├── README.md                              # what it is, how a host wires it, in one page
├── docs/{PATTERNS.md,RUNBOOK.md,boundary.md}
├── observability/alerts.yml               # its alert rules (copied into the host's alerts.yml)
├── src/connected_apps/
│   ├── __init__.py                        # configure(), the public names
│   ├── host.py                            # ConnectionSource, FlowStore, Identity: what a host provides
│   ├── settings.py                        # ConnectedAppsSettings
│   ├── catalog/
│   │   ├── types.py                       # AppDefinition, ToolDefinition, OAuth2Method, SecretMethod
│   │   ├── registry.py                    # the catalog, filtered by what is enabled and configured
│   │   └── {gmail,googledrive,googlesheets,googledocs,googlecalendar,notion,slack,slackbot,telegram,x,facebook}.py
│   ├── assets/logos/*.svg
│   ├── vault.py                           # MultiFernet sealing
│   ├── store.py                           # ca_connections, ca_connection_events (fixed SQL, tenant in every WHERE)
│   ├── flows.py                           # start/complete OAuth (state, PKCE, cookie binding), connect a secret
│   ├── tokens.py                          # access token cache, serialized refresh, needs_reconnect
│   ├── accounts.py                        # which connection a call uses (research.md R4)
│   ├── runner.py                          # run(tool_id, args, account): token, provider call, scrub, bound, frame
│   ├── providers/
│   │   ├── oauth.py                       # authorize URL, code exchange, refresh, revoke: one per provider config
│   │   ├── google/{gmail,drive,sheets,docs,calendar}.py
│   │   ├── notion.py  slack.py  telegram.py  x.py  facebook.py
│   ├── http.py                            # framework-free handlers (research.md R11)
│   ├── scrub.py                           # token shapes of every provider, applied to every output
│   ├── metrics.py                         # OpenTelemetry API counters
│   ├── migrate.py                         # applies sql/ to a database
│   └── sql/001-connections.sql
└── tests/                                 # hermetic; test_boundary.py fails on an import of app/ or of anything not in pyproject

app/connections_integration/               # NEW: the only app code that imports connected_apps
├── __init__.py                            # configure() with the app's pool, Redis flow store, settings
├── adapter.py                             # implements the ConnectedApps port over the package
└── http.py                                # identity mapping for the router

app/ports/outbound/connected_apps.py       # NEW: ToolSpec, AccountRef, Refusal, ConnectedApps, the Slot
app/bootstrap.py                           # + one entry: connected_apps -> connections_integration.adapter
app/domains/shared/app_tools.py            # NEW: catalog ToolSpecs -> StructuredTools (ctx, idempotent, timeout, display)
app/domains/assistant/                     # NEW domain: prompt.md, domain.py, display.py (from the catalog), opts into every enabled app
app/ports/outbound/domains.py              # AgentManifest gains `apps: tuple[str, ...]`
app/agent/graph/hitl.py                    # the card asks the port which account a connected-app call would use; records it with the pause
app/adapters/inbound/api/routers/apps.py   # NEW: maps connected_apps.http to FastAPI under /v1/apps
app/adapters/inbound/api/routers/chat.py   # resume: refuse a decision on a personal-connection call by anyone but its owner
app/core/config.py                         # Settings inherits ConnectedAppsSettings
app/core/scrubbing.py                      # + the package's token shapes (or calls connected_apps.scrub)
postgres-init/50-connected-apps.sql        # copy of the package's sql, held equal by a test
deploy/shared/appdata-migrate.sh           # + 50-connected-apps.sql
services/authlimit/routes.json             # + /v1/apps routes and classes
deploy/shared/caddy/gateway.caddyfile      # + callback block with address_limit signin
observability/prometheus/alerts.yml        # + the package's two alerts (copied)
bruno/apps/*.bru                           # one request per route
.env.example                               # every new setting
Makefile, pyproject.toml                   # PYTHONPATH, pytest pythonpath, mypy files/mypy_path, ruff src, coverage source

web/src/features/apps/                     # NEW
├── AppsPage.tsx                           # tabs, search, categories, card grid
├── AppCard.tsx
├── AppDetailPage.tsx                      # header, split Connect button, Connected Accounts, Tools
├── ConnectButton.tsx                      # For you / For your team menu; secret dialog for Telegram
├── AccountsList.tsx                       # Yours / Team, rename, In use, ⋯ Reconnect / Use this one / Disconnect
├── ToolsList.tsx                          # search, accordion rows: Description, Tool ID, tier label, arguments
├── ConnectCard.tsx                        # in-chat card for not_connected / needs_reconnect, then Continue
├── ConnectedLanding.tsx                   # "/apps/connected": "Connected. You can close this tab."
├── api.ts  queries.ts  index.ts
└── apps.test.tsx

tests/connections/                         # app side: boundary, seam, tools, routes, resume rule, copies of schema and alerts
```

**Structure decision**: a package plus a thin host layer. The package's boundary test (`packages/connections/tests/test_boundary.py`) and the app's (`tests/connections/test_connections_core_boundary.py`, which allows `connected_apps` imports only under `app/connections_integration/`) are written in PR 1, before anything else, so no later phase can blur it.

## Delivery: one PR per step

The whole feature is several thousand lines; the repository's limit is about 400 hand-written lines per PR, 1,000 at most. Each row is one PR and one phase of [tasks.md](tasks.md), in order. Each ends green and leaves `main` shippable: nothing is visible to a person until PR 2, and no real provider can be connected until PR 7, by which time the owner-only approval rule (US7) is in.

| PR | Phase in tasks.md | What lands | Rough size |
|---|---|---|---|
| 0 | (this PR) | spec, plan, research, data model, contract, quickstart, tasks | docs only |
| 1 | 1-2 Setup, Foundational | the package, both boundary tests, settings, catalog types, vault, store, schema, the host seam, the app's wiring; this spec moves into the package | ~700 |
| 2 | 3 US1 Browse | read handlers, `/v1/apps` read routes, front door, Bruno, the Apps page and an app's page | ~900 |
| 3 | 4 US2 Connect | OAuth and secret flows against a fake provider, the callback, the connect button, the accounts list (read-only) | ~900 |
| 4 | 5 US3 The agent acts | accounts, tokens, runner, the port, the adapter, `app_tools`, `AgentManifest.apps`, the card's account, the `assistant` domain | ~900 |
| 5 | 6 US4 On demand | the refusal object, the in-chat connect card, the landing page, Continue | ~400 |
| 6 | 7 US7 Owner-only approval | the resume rule and the card for every channel | ~300 |
| 7 | 8 Gmail and Calendar | the Google config and the first two real apps, run live (**MVP complete**) | ~800 |
| 8 | 9 US5 Manage | rename, choose, reconnect, disconnect and revoke | ~500 |
| 9 | 10 US6 Team | team connections and scope limits | ~300 |
| 10 | 11 Drive, Sheets, Docs | three Google apps; the tool-count measurement (research.md R10) | ~800 |
| 11 | 12 Notion | | ~350 |
| 12 | 13 Slack and Slack bot | needs PR 9 (the bot is team only) | ~500 |
| 13 | 14 Telegram | the secret method's first real app | ~250 |
| 14 | 15 X | | ~300 |
| 15 | 16 Facebook Pages | the Page choice step | ~450 |
| 16 | 17 Polish | alerts, package docs, app-side patterns, CLAUDE.md, the Playwright path, the live checks; the constitution PATCH as its own PR | ~400 |

PRs 8 and 9 depend only on PR 3; PRs 10, 11, 13, 14 and 15 are independent of each other once PR 7 (Google config, for PR 10) or PR 4 (the rest) is in.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
|---|---|---|
| A second self-contained package, and a reading of the constitution's package rule that tools may reach this one through a port (research.md R2) | the user asked for a feature they can lift into another project; tools are the point of this one | a module under `app/` would be simpler today and could not be lifted; a generic tool or a package-side LangChain dependency would break Principle III or the package's independence. A constitution PATCH that states the rule per package is proposed in PR 16. |
