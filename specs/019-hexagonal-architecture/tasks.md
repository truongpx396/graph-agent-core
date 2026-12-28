---
description: "Ports and adapters: the work as it was done"
---

# Tasks: Ports and Adapters

**Reading this file**: reconstructed 2026-12-27 from PR #220. `[X]` is built, with where it is today; `[ ]` is a gap that is still open. Ids are new: the work was not tracked by task.

## Phase 1: Foundational

- [X] T001 Measure the violations and write the rule as a ratchet: `tests/core/test_architecture_layers.py`
- [X] T002 `Slot` and `PortNotBoundError`: `app/ports/slot.py`
- [X] T003 The composition root: `app/bootstrap.py`

## Phase 2: User Story 1 and 2, one port family at a time

- [X] T004 Cost: `app/ports/outbound/cost.py`, `app/adapters/outbound/postgres/`
- [X] T005 Sessions, the tool-call ledger, the checkpointer and the domain catalog
- [X] T006 Retrieval, with `AccessScope` in place of a Qdrant filter: `app/ports/outbound/retrieval.py`, `app/core/security.py`
- [X] T007 The LLM and the ML service: `app/ports/outbound/{llm,classification,screening}.py`
- [X] T008 The domains' outward calls: web, notify, sandbox
- [X] T009 Each domain's repository: `app/domains/<module>/ports.py` and `store.py`
- [X] T010 Fakes held to the same Protocols: `tests/fakes/`

## Phase 3: User Story 3

- [X] T011 Every entrypoint calls `wire()`: `tests/core/test_entrypoints_wire.py`

## Phase 4: Polish

- [X] T012 `docs/ARCHITECTURE.md`; ENGINEERING_PATTERNS.md 90
- [X] T013 Repairs: integration fixtures bound to the real adapters (`tests/integration/postgres_adapters.py`), and a CI step that named a moved module

## Later

- [X] T014 The driving and driven sides split, the business modules, and `app/platform/` (#241 to #248)
- [ ] T015 What `ARCHITECTURE.md`, "Not done, and why", still lists
