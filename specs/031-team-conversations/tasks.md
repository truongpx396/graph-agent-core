---
description: "Team conversations, system runs and turn hints: the work as it was done"
---

# Tasks: Team Conversations, System Runs and Turn Hints

**Reading this file**: reconstructed 2026-12-27 from PRs #359, #360, #372, #375 and #376; none of the three specs had a task list. `[X]` is built, with where it is; `[ ]` is a gap the specs disclosed and that is still open.
Ids are new.

## Part 1: shared conversations (031, #359)

- [X] T001 The role claim read, cleaned and signed: `services/authlimit/internal/{roles,extjwt,identity}/`
- [X] T002 [US1] The pure rule: `app/core/session_access.py`
- [X] T003 [US2] [US3] `authorize` on every route that touches a conversation: `app/agent/runtime/sessions.py`, `routers/chat.py`
- [X] T004 [US3] The team's lists, the index, the owner's row marked: the sessions port and store, `postgres-init/30-chat-sessions-shared-index.sql`
- [X] T005 [US4] The web client: the tag, the read-only composer, the author, no buttons for who cannot decide
- [X] T006 Constitution 4.0.0, ACCESS_PATTERNS.md 140 to 142
- [ ] T007 **HUMAN** A person with a role through the web client's real sign-in
- [ ] T008 Two approvers answering at once, raced
- [ ] T009 An access list for one conversation

## Part 2: system runs (032, #360)

- [X] 032-T001 [US032-1] The closed form and who may start one: `app/core/system_runs.py`
- [X] 032-T002 [US032-2] The start, once for each event, with its compensation: `app/agent/runtime/system_runs.py`, `POST /v1/system-runs`
- [X] 032-T003 [US032-3] The flag, the runner barred, the notice of a pause: `sessions.py`, `postgres-init/31-chat-sessions-shared-flag.sql`
- [X] 032-T004 [US032-4] The caps, the expiry sweep, the alert: `system_run_expiry.py`, `make expire-system-runs`
- [X] 032-T005 The service account's token measured on a real Casdoor
- [X] 032-T006 Constitution 5.0.0, ACCESS_PATTERNS.md 143 to 145
- [ ] 032-T007 A load test of the caps

## Part 3: turn hints (035, #372, #375, #376)

- [X] 035-T001 The audience rule, proved equal to `decide(READ)`: `app/core/hint_audience.py`
- [X] 035-T002 The bus and its adapter: `app/ports/outbound/hints.py`, `app/adapters/outbound/redis/hints.py`
- [X] 035-T003 [US035-1] The worker publishes: `app/agent/runtime/hints.py`, `agent_worker.py`
- [X] 035-T004 [US035-1] The route, its bounds, the drain: `routers/hints.py`
- [X] 035-T005 [US035-1] The web client: `web/src/shared/api/hints.ts`, `web/src/app/{hints,refresh}.ts`
- [X] 035-T006 `settled` when a paused run is cancelled: `stream.cancel_run`
- [ ] 035-T007 **HUMAN** Through the real front door, in identity mode, with a team conversation
- [ ] 035-T008 Fan-out measured with many open pages
- [ ] 035-T009 A dashboard panel or an alert for the hint counters
