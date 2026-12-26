# Feature Specification: Ports and Adapters

**Feature Branch**: `019-hexagonal-architecture` (#220)

**Created**: 2026-10-31

**Status**: built, in one PR at the owner's request (a commit series, one port family per commit). The design record is [`ARCHITECTURE.md`](../../docs/ARCHITECTURE.md); this file states
what was required and how it was checked. It was written as a single file, because the work was one refactor with a measured worklist and not a feature; the other standard files were
reconstructed on 2026-12-27 from the merged code, the PR and `ARCHITECTURE.md`.

## Why

A review of the import graph found the project layered, not hexagonal: 4 `Protocol`s in 24k lines; the cost policy, the graph, the shared tools and the domain tools importing `psycopg`,
`httpx`, `openai`, `langchain_openai`, `qdrant_client` and the adapter modules directly; the security kernel carrying a Qdrant type; the runtime importing the concrete domain registry; and
no test that would have caught any of it. One AST pass measured the worklist: 40 violations in 26 files.

## User Scenarios & Testing

*(Reconstructed 2026-12-27. The users of this feature are the people who change the code.)*

### User Story 1 - A wrong import fails the build (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a module of the application, **When** someone imports a database driver or an adapter in it, **Then** a test fails and names the file and the import.
2. **Given** the list of known violations, **When** one is fixed, **Then** the test fails until it is removed from the list.

### User Story 2 - A system is replaced in one place (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a port, **When** its adapter is replaced, **Then** only the composition root changes.
2. **Given** a test, **When** it binds a fake to a port, **Then** the fake is held to the same Protocol as the adapter.

### User Story 3 - A process that forgot to bind its ports is found before it ships (Priority: P1)

**Acceptance Scenarios**:

1. **Given** an entrypoint that never calls `wire()`, **Then** a test fails.
2. **Given** a port with no adapter bound, **When** the application uses it, **Then** it raises an error that names the port; nothing defaults.

### Edge Cases

- An import nested in a function counts: the scan reads the syntax tree, not the top of the file.
- Calling `wire()` twice never replaces an adapter somebody chose on purpose.

## Requirements

- **FR-1** The application (`app/agent`, `app/domains` minus the adapter files) imports no infrastructure client and no adapter. The kernel (`app/core` minus the platform modules) and the ports import nothing above them.
- **FR-2** Every external system the application uses is reached through a `Protocol` in `app/ports/`, bound at one composition root (`app/bootstrap.py`). An unbound port fails closed.
- **FR-3** Every process that runs the application binds the ports before it does anything else, and a test fails the build if one does not.
- **FR-4** Behaviour is unchanged: the moved SQL and HTTP are verbatim, every fail-open and fail-closed choice and every degrade counter stays where it was.
- **FR-5** A fake and an adapter are held to the same Protocol by a test, so a test double cannot drift.
- **FR-6** The dependency rule is enforced as a ratchet: a ledger of the violations that existed, which could only shrink, and ended empty.

## Success criteria and how they were checked

| Criterion | Result |
|---|---|
| The ledger of layering violations | 40 entries at the start, empty at the end (`tests/core/test_architecture_layers.py::LEDGER`) |
| Hermetic suite | 4,888 passed and 1 skipped (the baseline on `main` was 4,786, so ~100 tests were added); the one failure on the baseline was `tests/scripts/test_usage_reconcile.py`'s sigterm test, which passes alone and failed on `main` under load before this change, and did not fail in the last full runs |
| `make lint`, `make typecheck` | clean (ruff; mypy over 285 files) |
| An entrypoint that forgets `wire()` | fails `tests/core/test_entrypoints_wire.py` (mutation-checked on `scripts/seed.py`) |
| A forbidden import | fails `tests/core/test_architecture_layers.py` (mutation-checked with `import psycopg` in `app/agent/cost/spend.py`) |
| The integration, live and e2e tiers | **not run** (Docker and models); every test in them still collects, and their Postgres fixtures were rewritten to bind the real adapters (`tests/integration/postgres_adapters.py`) |

## Assumptions

- LangGraph and LangChain core stay in the application ring: the agent is a LangGraph graph. `ARCHITECTURE.md`, "Decisions", says why.
- Billing was the first port and keeps its own (`app/billing_integration/port.py`).

## Not done

See "Not done, and why" in `ARCHITECTURE.md`: the inbound adapters and the ingest pipeline still reach some infrastructure directly (they are adapters by the rule); the constitution is not amended (a MINOR addition, through `/speckit-constitution`).
