# Research: Ports and Adapters

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Status**: Retrospective, written 2026-12-27 from PR #220, [`ARCHITECTURE.md`](../../docs/ARCHITECTURE.md) and the code. Where no rejected alternative was recorded, the entry says so.

### R1. How much was there to fix?

**Decision**: measure before designing. **Finding**: one pass over the syntax trees of `app/` found 4 `Protocol`s in 24,000 lines and 40 import violations in 26 files: the cost policy
opened Postgres, the graph built its own `ChatOpenAI`, the shared tools called Qdrant, and the security kernel imported `qdrant_client`.
**Evidence**: PR #220, "What and why".

### R2. How does the application reach an adapter?

**Decision**: `Slot`, a typed module-level name read at call time and bound once at the composition root. **Rationale**: it is the idiom the billing port already used, with a type, a
name in the error and a way to list every seam. **Alternatives considered**: an argument through every call (rejected: the callers are graph nodes, tools and CLIs).
**Evidence**: the docstring of `app/ports/slot.py`.

### R3. What does an unbound port do?

**Decision**: raise `PortNotBoundError`, naming the port. **Rationale**: a default adapter would put the application back in the business of knowing which one is real.
**Evidence**: `app/ports/slot.py`; `tests/core/test_bootstrap.py`.

### R4. How is the rule introduced on a code base that breaks it?

**Decision**: a ratchet. `LEDGER` listed the 40 violations; the test failed on one that was not listed and on a listed one that no longer existed. It ended empty.
**Alternatives considered**: none recorded.
**Evidence**: `tests/core/test_architecture_layers.py`.

### R5. What does the security kernel return, if not a Qdrant filter?

**Decision**: `AccessScope`, in store-neutral terms (tenant, kind, owner, retention cutoff); the adapter turns it into the pre-filter. **Rationale**: Principle I must not depend on a
store's type, and `DocumentIndex.search` cannot be called without a scope. **Evidence**: `app/core/security.py`; `app/adapters/outbound/qdrant/qdrant_store.py`.

### R6. Can the checks fail?

**Decision**: every scanner has tests of itself, and two mutations were run: `import psycopg` in the spend module, and a deleted `wire()` in the seed script. Both failed the build.
**Evidence**: `spec.md`, "Success criteria and how they were checked".

### Not verified at the time

The integration, live and e2e tiers were not run locally; CI's integration job passed on the PR, after fixtures that only looked right were repaired.
