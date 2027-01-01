# Contract: Knowledge Pages

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md). The shapes are in `openapi.json` (tag `knowledge`); requests to try are in `bruno/Knowledge/`.

| Request | Who | Behaviour |
|---|---|---|
| `GET /v1/knowledge/pages`, `/pages/{id}`, `/export` | anyone who may open one of the page's domains | published pages; an editor also gets drafts, counts and versions. Any other page is a 404 |
| `GET /v1/knowledge/review`, `/documents` | an editor | anyone else gets an empty list with `can_edit: false` |
| `POST /pages`, `PATCH /pages/{id}`, `POST /pages/{id}/facts` | an editor | 422 for a title or statement a page may not hold |
| `POST /facts/{id}/decide` | an editor | `accept`, `reject`, `reopen`; 409 when it was decided meanwhile, or the page named has other readers |
| `POST /pages/{id}/publish` | an editor | 409 when `expected_version` is not the published one, or nothing is accepted |
| `POST /pages/{id}/unpublish` | an editor | the page leaves the readers and the assistants |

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
