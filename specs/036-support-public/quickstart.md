# Quickstart: Validate `support-public`

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contract**: [contracts/domain-audience.md](./contracts/domain-audience.md)

**Status**: Retrospective, written 2026-12-27; "Not verified" is the original text. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/domains/support/test_public_domain.py tests/agent/graph/test_audience.py \
  tests/core/test_domain_access.py tests/core/test_knowledge_scope.py tests/core/test_knowledge_access.py \
  tests/adapters/inbound/api/test_domain_access_api.py tests/adapters/inbound/api/test_ingest_knowledge_editors.py
```

**Expected** (observed 2026-12-27): `85 passed`.

| Requirement | Evidence |
|---|---|
| FR-001, FR-002, FR-008, SC-002 | `tests/core/test_knowledge_scope.py`, `tests/agent/graph/test_audience.py` |
| FR-003 | `tests/agent/graph/test_audience.py` |
| FR-004, SC-003 | `tests/core/test_domain_access.py`, `test_domain_access_api.py` |
| FR-005 to FR-007 | `tests/domains/support/test_public_domain.py`, `test_domain_access.py` |
| SC-001 | Tier 2 |

## Tier 2: real services (Docker)

`tests/integration/test_tenant_isolation_real_qdrant.py` and `tests/integration/test_support_tickets_by_requester_real_postgres.py`.

## Tier 3: manual

Follow "Rollout" in [plan.md](plan.md). Then sign in as a customer: only `support-public` is listed; ask about a page you tagged and one you did not; open a ticket and approve it. Run `make prompt-check` for the behaviour cases (it
spends the hosted model's quota).

## Not verified

- **No live model run.** The prompt, the skill and the 15 behaviour cases for `support-public` were written, not judged: `make prompt-check` (about 5 minutes, a hosted model's quota) has not been run on them, and no DeepEval suite exists for the domain. Treat its wording as a first draft.
- **Nothing was run through a real front door or a real sign-in.** The role checks are tested with the identity installed through the dependency, as the editor-role tests are; no Casdoor token carrying `staff` or `customer` was minted. A customer's first sign-in is the first thing to try.
- **A real Postgres run of `open_ticket`.** It uses the store method `create_ticket` already uses; its SQL was not run again.
- **The web client in a browser.** Types were regenerated and `suggestions.json` has entries for the new domain; the page was not opened.
- **A deployment that serves it.** `AGENT_WORKER_DOMAINS` must name `support-public` (dev's `all` does); no worker was started with it.

## Troubleshooting

| You see | It means |
|---|---|
| a customer sees the staff's assistants | `STAFF_ROLES` is empty |
| the assistant finds nothing | no page is tagged `support-public` |
| the staff sign-in loses its domains | their token has none of the roles in `STAFF_ROLES` |
| a turn never starts | no worker serves the domain: `AGENT_WORKER_DOMAINS` |
