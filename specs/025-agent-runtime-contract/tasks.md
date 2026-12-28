# Tasks: A Runtime Contract an Agent Platform Can Drive

## Part 1: the contract (025), one pull request per step

Item codes (A1, B2, C5) are the sections of [AGENT_PLATFORM_ALIGNMENT_PLAN.md](../../docs/AGENT_PLATFORM_ALIGNMENT_PLAN.md).

### Phase 1: contract

- [x] **PR1** the 4.0.0 contract and A1 `status`
  - [x] event models, `approval_superseded`, version, accepted-break entries, web types
  - [x] `queued` with the job, `started` from the worker, deadline keyed on a worker's event
  - [x] tests, pattern, diagrams, README
- [x] **PR2 to PR4**, one pull request at the owner's request
  - [x] A2 tool `call_id`, `label`, `tier`, `outcome`, `duration_ms`, `summary`, with a `display.py` beside each domain's tools
  - [x] A3 approval `items` and `approval_id`, `approval_superseded`, `pending_approval` parity, Telegram and the CLI send the id
  - [x] A4 `usage` event and A8 error `kind`
  - [x] a stop pressed while a turn is queued now runs nothing (found building step 1)
  - [x] a reclaimed resume answers only the pause it first found (found building step 3)

### Phase 2: web UI, in `web/`

- [x] **PR5 to PR8**, one pull request at the owner's request
  - [x] B11 `web/DESIGN.md` and a vitest guard
  - [x] B2 activity rail and B3 honest status, with reconnect from `Last-Event-ID`
  - [x] B1 approval card; the page sends `approval_id`
  - [x] B4 turn footer, B6 blocked and failed, B9 copy, B10 states
- [x] asked for after phase 2: `tool_start.subject`, so a step says what it is about (4.2.0)

### Phase 3: discovery

- [x] **PR9 and PR10**, one pull request at the owner's request (4.3.0)
  - [x] A6 `GET /v1/runtime` and the manifests' display fields
  - [x] A7 `read_only`
  - [x] A5 `GET /chat/approvals`, `?domain=*` on the session list
  - [x] B5 "Needs you", B7 domains from the card, B8 composer
- [x] **Follow-up**: `chat_sessions.approval_waiting` (`postgres-init/27`), so the approvals list reads marked conversations, not the 50 newest

### Phase 4: integration

- [x] **PR11** C5 recorded sequences in `tests/contract/` and [`docs/INTEGRATION.md`](../../docs/INTEGRATION.md) with C1 to C4
  - [x] a turn taken over from a dead worker now says `retry` before writing the answer again (found by the recordings)
- [ ] **PR12** A9 run API with signed callbacks, only when a consumer needs it (none yet, so not built)

## Part 2: trusted platforms (026)

*(Reconstructed 2026-12-27 from its plan and PRs #327 and #328. Ids are new.)*

- [X] 026-T001 [US026-1] Registrations read at start, a second kind of token, the marked tenant and user: `services/authlimit/`
- [X] 026-T002 [US026-2] The approval switch on `POST /chat/resume`
- [X] 026-T003 [US026-3] The domain check, and a refusal on a route the table does not list
- [X] 026-T004 [US026-4] A limit for the platform as a whole, and a block that stays until it is removed
- [X] 026-T005 One log line for each approval answer, in the API
- [X] 026-T006 Shared vectors with platform cases, read by Go and Python: `testdata/auth-vectors/platform.json`
- [X] 026-T007 Constitution 2.0.0; the guide's identity section; ACCESS_PATTERNS.md 126
- [ ] 026-T008 A platform acting for people who have accounts here (`plan.md`, "Later")

## Part 3: the Paperclip adapter (027)

*(Reconstructed 2026-12-27 from its plan and PR #334. Ids are new.)*

- [X] 027-T001 [US027-3] The operator's file: `integrations/paperclip/src/config.ts`
- [X] 027-T002 [US027-1] A run, its conversation, the answer on the task: `integrations/paperclip/src/{execute,message,runtime,paperclip}.ts`
- [X] 027-T003 [US027-2] Cards, and whose answer counts: `integrations/paperclip/src/cards.ts`
- [X] 027-T004 Tests that replay the runtime's recordings; CI job `paperclip-adapter`; the boundary test
- [X] 027-T005 CHANNEL_PATTERNS.md 131 and the README
- [ ] 027-T006 **HUMAN** Run it on a real Paperclip server
- [ ] 027-T007 **HUMAN** Decide whether the constitution's language rule needs an amendment for it (`plan.md`, "Complexity Tracking")
