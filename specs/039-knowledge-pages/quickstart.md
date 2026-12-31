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

## Not verified

No run on the dev stack: the reading was measured with the real models and stores in memory (RETRIEVAL_AND_MODEL_PATTERNS.md 224). No real PDF. No person has reviewed the facts it made.
