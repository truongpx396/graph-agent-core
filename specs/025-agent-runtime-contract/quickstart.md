# Quickstart: Validate the Runtime Contract, Trusted Platforms and the Paperclip Adapter

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/contract tests/core/test_paperclip_adapter_boundary.py tests/adapters/inbound/api/test_pending_approval_endpoint.py \
  tests/agent/graph/test_approval_binding.py tests/agent/graph/test_approval_fields.py tests/agent/graph/test_platform_rules.py
make authlimit-test                                                       # the front door, in Go
cd integrations/paperclip && npm ci --ignore-scripts && npm test          # the adapter
```

**Expected** for the Python line (observed 2026-12-27): `119 passed`.

| Requirement | Evidence |
|---|---|
| FR-001, FR-002, FR-010 to FR-013, FR-030 to FR-032 events, order, kinds | `tests/contract/test_recordings.py` and its recordings |
| FR-020, FR-021 what an approval says and what it applies to | `tests/agent/graph/test_approval_fields.py`, `test_approval_binding.py` |
| FR-042 the pending approval read back | `tests/adapters/inbound/api/test_pending_approval_endpoint.py` |
| SC-003 a platform needs only the document, the card and the guide | `tests/contract/test_integration_guide.py` |
| 026-FR-001 to 026-FR-009 | the tests of `services/authlimit/`, and the vectors in `testdata/auth-vectors/platform.json` read by both languages |
| 027-FR-001 to 027-FR-009 | `integrations/paperclip/test/` |
| the adapter imports nothing of the app | `tests/core/test_paperclip_adapter_boundary.py` |

## Tier 2: real services

`make test-integration` covers the publish transaction (`tests/integration/test_queue_real_redis.py`) and the mark on a waiting conversation (`tests/integration/test_approval_mark_real_postgres.py`).
`make authlimit-smoke` runs the front door.

## Tier 3: manual

1. **No worker**: `make serve` and no worker; send a turn. The page says it is waiting to start, then that no worker answered.
2. **A platform**: register one with a test key as [contracts/platform-token.md](contracts/platform-token.md) says, sign a token for a user nobody has seen, and send a turn. Then name a tenant it was not
   registered for: refused.
3. **Paperclip**: follow [its README](../../integrations/paperclip/README.md) on a real server. **Nobody has done this yet.**

## Troubleshooting

| You see | It means |
|---|---|
| a recording test fails after a change | what a client receives changed: if on purpose, `make contract-record`, and the adapter's CI job runs against the new files |
| `approval_superseded` | the pause shown is not the one waiting; read the pending approval again |
| every request of a platform is refused | its registration, its key, its tenant list or its clock; the door counts refusals by reason |
