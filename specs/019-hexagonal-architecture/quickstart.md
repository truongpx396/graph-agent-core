# Quickstart: Validate the Dependency Rule

**Feature**: [spec.md](./spec.md) | **Contract**: [contracts/dependency-rule.md](./contracts/dependency-rule.md)

**Status**: Retrospective, written 2026-12-27. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/core/test_architecture_layers.py tests/core/test_entrypoints_wire.py tests/core/test_bootstrap.py tests/fakes
```

**Expected** (observed 2026-12-27): `151 passed`.

| Requirement | Evidence |
|---|---|
| FR-1, FR-6 the import rule and the ratchet | `tests/core/test_architecture_layers.py` |
| FR-2 one composition root; an unbound port fails closed | `tests/core/test_bootstrap.py` |
| FR-3 every entrypoint wires | `tests/core/test_entrypoints_wire.py` |
| FR-5 a fake and an adapter share a Protocol | `tests/fakes/test_fakes.py` |
| FR-4 behaviour unchanged | the whole hermetic suite (`make test`) |

## Tier 2: real services (Docker)

`make test-integration`: the moved SQL against a real Postgres, and tenant isolation against a real Qdrant (`tests/integration/test_tenant_isolation_real_qdrant.py`).

## Tier 3: see it fail

Do not commit either change.

1. Add `import psycopg` to `app/agent/cost/spend.py` and run the first test file: it fails and names the file.
2. Remove the `wire()` call from `scripts/tools/seed.py` and run `tests/core/test_entrypoints_wire.py`: it fails.
