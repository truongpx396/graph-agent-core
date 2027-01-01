# Contract: Knowledge Pages

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md). The shapes are in `openapi.json` (tag `knowledge`); requests to try are in `bruno/Knowledge/`.

| Request | Who | Behaviour |
|---|---|---|
| `GET /v1/knowledge/pages`, `/pages/{id}`, `/export` | anyone who may open one of the page's domains | published pages; an editor also gets drafts, counts and versions. Any other page is a 404 |
| `GET /pages/{id}/related` | the page's readers | the pages that name this one or share a document with it, among those the caller may open, each with the reason; an editor also gets contradictions |
| `GET /search?q=` | anyone, over the published pages they may open | lines that have every word, without case and accents; 2 to 100 characters, at most 20 pages with 3 lines each |
| `GET /v1/knowledge/review`, `/documents` | an editor | anyone else gets an empty list with `can_edit: false` |
| `POST /pages`, `PATCH /pages/{id}`, `POST /pages/{id}/facts` | an editor | 422 for a title or statement a page may not hold |
| `POST /facts/{id}/decide` | an editor | `accept`, `reject`, `reopen`; 409 when it was decided meanwhile, or the page named has other readers |
| `POST /pages/{id}/publish` | an editor | 409 when `expected_version` is not the published one, or nothing is accepted |
| `POST /pages/{id}/unpublish` | an editor | the page leaves the readers and the assistants |
| `GET /documents/{id}` | an editor, or staff once a published page they may read quotes it | its newest version's text as blocks, credentials masked, and where published pages quote it; otherwise a 404 |
| `GET /documents/{id}/changes` | an editor who may open the document's domains | every page it says something on, or contradicts, with those facts |
| `GET /map` | anyone who may open one of the page's domains | a reader gets published pages and the documents they share; an editor also gets contradictions |
| `POST /drafts` (with `X-Domain`) | an editor who may read the conversation | unsaved facts from what people wrote; 404 for a conversation they may not read, 409 while it runs or waits for an answer, 503 when the model or the spending limit says no |
| `POST /drafts/keep` (with `X-Domain`) | the same | puts the chosen ones on the review list, each checked against the conversation again; `kept` counts the new ones |

A citation in an answer carries `page_id` when its source is a page.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | Nothing is published without an editor's accept and publish | `tests/knowledge/store_cases.py`, `tests/adapters/inbound/api/test_knowledge_pages.py` |
| 2 | A quote is the document's own words | `tests/core/test_knowledge_pages.py` |
| 3 | A page's readers are its documents' | the same three, and `tests/integration/test_knowledge_pages_real_postgres.py` |
| 4 | No document search returns a fact, and no delete reaches another tenant's | `tests/integration/test_document_delete_real_qdrant.py` |
| 5 | A withdrawn line leaves the page and its search copy before anyone reviews | `tests/knowledge/test_pages.py` |
| 6 | The reading has no tool and is metered | `tests/knowledge/test_reading.py` |
| 7 | A draft is a person's words, never the assistant's, and is stored only when chosen | `tests/knowledge/test_drafts.py` |
| 8 | A page takes no document's place in a search | `tests/agent/tools/test_tools.py` |
| 9 | Nobody opens a document whose tags do not answer them, and a customer opens none | `tests/adapters/inbound/api/test_knowledge_pages.py` |
| 10 | No link, related page or search result names a page the caller may not open, nor a title nobody published | the same |
