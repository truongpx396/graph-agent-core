# Implementation Plan: Knowledge Pages

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Tasks**: [tasks.md](tasks.md)

## Summary

The ingest worker hands each upload to `app/knowledge/`, which keeps the document's sentences in Postgres. A loop beside the upload jobs reads one waiting document at a time: a model with no tool names facts by sentence number, pure code checks them, search finds the nearest known facts, a second call says what each does to them, and code checks that. A knowledge editor decides over the API. Publishing writes a version in Postgres and then the page's search copy, as a document of its own.

## Project Structure

```text
app/core/knowledge_pages.py                       # the rules: sentences, checks, relations, what a page says, who may see it (pure)
app/knowledge/{reading,facts_index,pages}.py      # the flow
app/ports/outbound/knowledge_pages.py             # the port
app/adapters/outbound/postgres/knowledge_pages.py # its adapter
app/adapters/inbound/api/routers/knowledge.py     # /v1/knowledge/...
app/adapters/inbound/workers/ingest_worker.py     # _keep_for_pages, _pages_loop
postgres-init/{53,54}-*.sql                       # the usage kinds; the tables
```

## Constitution Check

- **I (tenant isolation).** Every method takes the tenant and filters on it in the statement; facts are points of their own kind behind `Policy.lower`; a delete by id also names the tenant and the kind. The tenant of a reading is the uploader's, from the job. Proved on a real Postgres and a real Qdrant.
- **II (approval).** No tool is added. The writes are a person's own requests over HTTP, each for a knowledge editor only. An assistant cannot publish, accept or start anything.
- **III (typed tools).** Not touched: no tool.
- **IV (exactly once).** No agent write. A repeated reading makes the same fact ids; a publish names the version it saw; a stated line's id is its page and words.
- **V (bounded).** 1,500 sentences a document, 60 a call, three attempts, a lease, one document per tenant at a time, the tenant's spending limits. Counted and alerted.
- **VI (untrusted content).** Amended: "Knowledge pages". Documents are framed as data; both calls have no tool and a closed answer; instructions to the assistant are dropped in the statement, the quote and the title.
- **VII (tests).** The in-memory store and Postgres are held to the same cases.
- **VIII (honest gaps).** RETRIEVAL_AND_MODEL_PATTERNS.md 224, "Gaps".

## Complexity Tracking

| What | Why | Simpler, rejected |
|---|---|---|
| Two pull requests far over the 1,000-line ceiling | The maintainer asked for the whole plan inside the two open ones | A pull request per step |
| Facts in Qdrant as well as Postgres | A new fact has to find the known one it changes, by meaning and not only by its words | Comparing with every known fact: a prompt that grows with the knowledge base |
