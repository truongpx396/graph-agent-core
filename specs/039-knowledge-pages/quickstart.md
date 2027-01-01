# Quickstart: Validate Knowledge Pages

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contract**: [contracts/knowledge-pages.md](./contracts/knowledge-pages.md). **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/core/test_knowledge_pages.py tests/knowledge tests/adapters/inbound/api/test_knowledge_pages.py \
  tests/adapters/inbound/workers/test_ingest_worker_knowledge.py tests/adapters/inbound/api/test_ingest_delete.py
```

| Requirement | Evidence |
|---|---|
| FR-001 | `test_ingest_worker_knowledge.py` |
| FR-002, FR-004 | `tests/core/test_knowledge_pages.py`, `tests/knowledge/test_reading.py` |
| FR-003, FR-007, FR-009, SC-004 | `tests/adapters/inbound/api/test_knowledge_pages.py` |
| FR-005, FR-006, FR-008 | `tests/knowledge/store_cases.py`, `test_pages.py`, `test_ingest_delete.py` |
| FR-010, FR-011 | `tests/knowledge/test_reading.py` |
| FR-012 | `tests/knowledge/test_pages.py` |
| FR-013 | `tests/adapters/inbound/api/test_knowledge_pages.py` |
| FR-014 | `tests/knowledge/test_drafts.py`, `tests/adapters/inbound/api/test_knowledge_pages.py` |
| The web pages | `cd web && npx vitest run src/features/knowledge src/app` |

## Tier 2: real services (Docker)

```bash
pytest -q -m integration tests/integration/test_knowledge_pages_real_postgres.py tests/integration/test_document_delete_real_qdrant.py tests/integration/test_usage_events_real_postgres.py
```

## By hand, on the dev stack

1. In `.env`: `KNOWLEDGE_PAGE_DOMAINS=ecorp`, and `KNOWLEDGE_EDITOR_ROLES` naming a role you have. `make up-all` applies the two SQL scripts.
2. Upload a short policy. `GET /v1/knowledge/documents` says `read` within a minute.
3. `GET /v1/knowledge/review`: each statement with its sentence. Accept one, publish its page.
4. Ask the assistant about it: the citation opens the page.
5. Upload the file again without that sentence: the line is gone from the page at once, and the review list has it.
6. In the web client, **Knowledge pages**: the same review with both sides, then Documents, "What it changes", and the Map.
7. In a conversation where you stated a rule, the book button above it: read it, pick, and find it on the review list under your name.

## Not verified

Run on the dev stack on 2027-01-01, signed in through the front door with a real browser and the hosted model: a policy uploaded, read, accepted (with one undo) and published; an answer that cited the page; a second document shown as a replacement from its date, accepted and republished; an answer with today's price and the later one; a rule drafted from a conversation and accepted. It found a check that dropped two true lines of seven (pattern 224), fixed since, and a repeated question still answered from the answer cache after the page had changed (GRAPH_PATTERNS.md 22, fixed since). Not run there: Export, a second person who may only read, a document's deletion, a phone. Both themes and a phone's width were looked at before, over the real API code with stores in memory. Drafting ran once with the real model on four made-up conversations. The reading was measured with the real models and stores in memory (RETRIEVAL_AND_MODEL_PATTERNS.md 224). No real PDF. No person has reviewed the facts it made.
