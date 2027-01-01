---
description: "Knowledge pages, in the two pull requests the maintainer asked for"
---

# Tasks: Knowledge Pages

`[X]` is built, with where it is. `[ ]` is open.

## Phase 1: the engine (#426)

- [X] T001 Constitution 5.2.0, Principle VI
- [X] T002 [US1] The rules: `app/core/knowledge_pages.py`
- [X] T003 [US1] The tables, the port, the adapter and the shared cases: `postgres-init/54-knowledge-pages.sql`, `tests/knowledge/store_cases.py`
- [X] T004 [US1] The reading: `app/knowledge/reading.py`, and its loop in the ingest worker
- [X] T005 [US2] Matching a new fact to a known one: `app/knowledge/facts_index.py`
- [X] T006 [US3] New versions, changed tags and deletes
- [X] T007 [US1] The API, its Bruno requests and its rate classes
- [X] T008 [US4] Published pages in search, and `page_id` on a citation
- [X] T009 Export as Markdown
- [X] T010 The usage kinds the database refused: `postgres-init/53-usage-event-kinds.sql`
- [X] T011 Measured on the 40 test documents

## Phase 2: what people see, and the measurement (#427)

- [X] T012 [US1] The pages, a page and the review list in the web client: `web/src/features/knowledge/`
- [X] T013 [US5] What a document changes: `GET /v1/knowledge/documents/{id}/changes`
- [X] T014 [US7] The map: `KnowledgeStore.links`, `MapView.tsx`
- [X] T015 [US6] Start a page from a question: `StartPage.tsx`, on `#/knowledge/new?question=...`
- [X] T016 [US8] Drafts from a conversation: `app/knowledge/drafts.py`
- [X] T017 [US4] Search with pages against the recorded baseline, and single-fact questions: 36 of 48 and 46 of 46, after pages were given their own places

## Phase 3: pages that read like pages

- [X] T023 [US1] The article, its edit address, the column of pages and the search by name: `Article.tsx`, `PageEditor.tsx`, `Side.tsx`
- [X] T024 [US1] The document viewer: `GET /v1/knowledge/documents/{id}`, `app/core/knowledge_text.py`, `DocumentView.tsx`

## Phase 4: pages that lead to one another

- [X] T025 [US1] Another page's title in a line is a link, and the related pages with their reasons: `app/core/knowledge_links.py`, `Article.tsx`, `Related.tsx`
- [X] T026 [US1] Search inside the pages, opening one at the line: `GET /v1/knowledge/search`, `Found.tsx`
- [X] T027 A reader keeps the published title until the page is published again: `Page.published_title`

## Open

- [x] T018 One document through the whole flow on the dev stack (2027-01-01, in a browser; what it found is in `quickstart.md`)
- [ ] T019 Tell editors that something waits
- [ ] T020 Read what was uploaded before the setting
- [ ] T022 Whether ANSWERS are better with pages: SC-003 found that search is not
- [ ] T021 The Unanswered list's button that starts a page, once #424 is merged
