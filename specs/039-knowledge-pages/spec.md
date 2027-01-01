# Feature Specification: Knowledge Pages

**Feature Branch**: `infra/rustfs-1.1.0` (#426: reading, review and publishing, over the API) and `feat/multi-document-eval` (#427: the web pages, the map, drafts and the measurement)

**Created**: 2026-12-31

**Status**: Built: US1 to US4 over HTTP in #426, the rest in #427. SC-003 is half met. Off until an operator names a domain

**Constitution**: 5.2.0 (Principle VI, "Knowledge pages").

## Why

An assistant answers from passages. When the answer needs two documents, or a rule changed, or two documents disagree, the passages are all it has: on 48 such questions the search put every passage needed among the five shown for 36, and ranked the replaced rule above the new one in 4 of 7 (`evals/baselines/search/`). Nobody in the company sees that two documents disagree until a customer does.

The research behind the choice, what a similar product does and what outside evidence says about graphs, is `docs/KNOWLEDGE_PAGES_RESEARCH.md`.

## User stories

- **US1 (P1), reviewing.** As a knowledge editor I see what a new document says, each statement beside the sentence it came from, and accept, reword or reject it. *Test: upload, review, accept, publish; a reader then sees the page and only that.*
- **US2 (P1), changes and conflicts.** As an editor I see a changed or contradicting rule beside the one it is about, and choose. *Test: upload a document that raises a limit; both quotes are shown; accepted in its place, the page says the new rule and what it was before.*
- **US3 (P1), a document that changes.** A page stops saying what its document no longer says without waiting for me. *Test: upload the file again without a rule; the line is gone from the page and waits for a decision.*
- **US4 (P2), answers.** As anyone who asks, I am answered from the page and can open it to see each line's original. *Test: the citation carries the page's id; the page quotes the document.*
- **US5 (P2), what does this change?** For a document I see every page and line it affects.
- **US6 (P2), a gap becomes a page.** A question nobody could answer starts a page; I state the answer, and the page names me.
- **US7 (P3), a map.** Around one page I see what it shares documents or conflicts with, and what is out of date or has no source.
- **US8 (P3), from a conversation.** From a team conversation I ask for drafts of what people settled there.

## Requirements

- **FR-001** A document is read only when the operator named a domain that uses it (`KNOWLEDGE_PAGE_DOMAINS`, empty by default). It is searchable at once either way, and a failure to read never fails the upload.
- **FR-002** The model names sentences; code copies the quote. A proposal the quote does not carry, or that holds a credential, an account number or an order to the assistant, is dropped and counted.
- **FR-003** Nothing is on a published page until a knowledge editor accepted it and published the page. Every line carries a quote or the person who stated it.
- **FR-004** A fact that repeats, changes or contradicts a known one is shown beside it. "Same" with other numbers, and "replaces" with nothing that says the rule changed, are shown as a conflict.
- **FR-005** A new version of a document: what it still says stays with no model asked; what it no longer says leaves the published page at once and waits for a decision.
- **FR-006** Deleting a document removes its facts from every page and every old version, before the delete is reported as done.
- **FR-007** A page has one audience, exactly its documents' domain tags. Someone who may not open one of them is told the page does not exist. A document whose tags change leaves its old pages.
- **FR-008** Every decision can be taken back, and undoing a replacement restores what the older fact was.
- **FR-009** Two editors cannot publish over each other: a publish names the version it saw.
- **FR-010** A refused sentence is not offered again by a later version of its document.
- **FR-011** Reading is metered on the uploader's tenant and stops at its spending limits. A document is given up after three attempts and says why.
- **FR-012** Published pages can be exported as Markdown with their sources quoted.
- **FR-013** For a document, every affected page and line is listed.
- **FR-014** Drafts from a conversation are made only when an editor who may read it asks, only from what people wrote in it, and nothing is kept that they did not choose.
- **FR-015** A page links the pages it names, says which pages lead to it and why, and its lines are found by their words; none of these tells a caller about a page, or a title, they may not read.

## Success criteria

- **SC-001** On the 40 test documents, no stored fact says what its quote does not.
- **SC-002** The changes and contradictions planted in them are shown to the editor. Measured: 12 and 14 of 14 in two runs.
- **SC-003** With pages published, the search finds more of what the 48 questions need than the recorded 36, and is no worse on single-fact questions. **Half met:** 36 of 48, the same as without pages, and 46 of 46 single-fact questions (RETRIEVAL_AND_MODEL_PATTERNS.md 225).
- **SC-004** No page, fact or quote reaches another tenant or a person who may not open its documents' domains.

## Out of scope

Links between pages used to answer (a trial found no gain). Editing a page's text by hand. Telling editors that something waits. Reading what was uploaded before the setting was turned on.
