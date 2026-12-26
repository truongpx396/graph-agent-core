# Contract: Audience, Domain Access and Knowledge Scope

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Reasoning: [`ACCESS_PATTERNS.md`](../../../docs/ACCESS_PATTERNS.md) 170 to 172.

## Declaring a customer-facing domain

`audience="public"` and `knowledge_domains` in the manifest. The graph does not build when it has an `outward` tool, an `auto_approvable` one, or no `search_docs` bound to the same scope.

## Over HTTP

| Request | Behaviour |
|---|---|
| any route with `X-Domain` | a domain the person may not open is the 422 of an unknown one, and the list in it holds only what they may open |
| an upload with `domains` | the document is tagged; only a person in `KNOWLEDGE_EDITOR_ROLES` may upload, when that is set |

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | A public domain never reads an untagged document | `tests/core/test_knowledge_scope.py`, `tests/integration/test_tenant_isolation_real_qdrant.py` |
| 2 | The search, the pre-fetch and a specialist share one scope | `tests/core/test_knowledge_scope.py`, `tests/agent/graph/test_audience.py` |
| 3 | A public domain cannot reach outside or run a write unasked | `tests/agent/graph/test_audience.py` |
| 4 | A refused domain is not confirmed to exist | `tests/core/test_domain_access.py`, `tests/adapters/inbound/api/test_domain_access_api.py` |
| 5 | A ticket belongs to its requester | `tests/domains/support/test_public_domain.py`, `tests/integration/test_support_tickets_by_requester_real_postgres.py` |
