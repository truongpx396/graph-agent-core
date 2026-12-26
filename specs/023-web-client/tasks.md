---
description: "The web client: the work as it was done"
---

# Tasks: The Web UI as a React Application

**Reading this file**: reconstructed 2026-12-27 from the plan's phases and PRs #291 and #292. `[X]` is built; `[ ]` is a gap that was disclosed and is still open. Ids are new.

## Phase 1: Setup (#291)

- [X] T001 The project, its lock file and dependency cooldown, `make web-*`, CI's `web` job: `web/package.json`, `make/web.mk`
- [X] T002 Constitution 1.5.0, "Web client"

## Phase 2: Foundational

- [X] T003 [US2] Generated types, the API client and the stream parser: `web/src/shared/api/`
- [X] T004 [US3] The module rule as a test: `web/src/test/architecture.test.ts`

## Phase 3: User Story 1, what the page did (#291)

- [X] T005 [US1] The live conversation: `web/src/features/chat/`
- [X] T006 [US1] Conversations, history, restoring a pause: `web/src/features/sessions/`
- [X] T007 [US1] Domains, tenant and principal, example questions: `web/src/features/workspace/`
- [X] T008 [US1] Sign-in with PKCE: `web/src/features/auth/`
- [X] T009 [US1] Upload with progress; light and dark: `web/src/features/uploads/`, `web/src/features/theme/`

## Phase 4: User Story 4, cutover (#292)

- [X] T010 [US4] Serve the build at `/` with the sign-in mode written in: `app/adapters/inbound/api/web_auth.py`
- [X] T011 [US4] Move the browser tests and front-door checks to the new page; delete the old page and script

## Later

- [X] T012 An image and a container of its own (#315): `web/Dockerfile`, `web/server/`

## Open

- [ ] T013 Sign-in for a second tenant against a real Casdoor
- [ ] T014 A run in Firefox and Safari
- [ ] T015 A rolling replacement of replicas while a page is open
