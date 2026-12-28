# Data Model: Ports and Adapters

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27. This feature adds **no table, no key and no setting**. Its entities are structural.

## 1. Ring

| Ring | Files | May import |
|---|---|---|
| ports | `app/ports/**`, `app/domains/<module>/ports.py` | the standard library, `pydantic`, the kernel, other ports |
| kernel | `app/core/*.py`, a module's pure `rules/` | the kernel and the ports; no infrastructure client |
| application | `app/agent/**`, `app/domains/**`, `app/ingestion/**`, `app/mailbox/**`, except adapter files | ports and kernel; no client, no adapter |
| adapters | everything else, `app/platform/**` included | anything inside them; `inbound/` and `outbound/` never each other |

`app/mailbox/` and the `rules/` rows came later (specs/033, and the finance domain); the rule is the same.

## 2. Slot (`app/ports/slot.py`)

| Field or method | Meaning |
|---|---|
| `name`, `port` | the name in an error; the Protocol the binding must satisfy |
| `provide(adapter)` | binds unless something is bound already; what `wire()` uses |
| `bind(adapter)` | replaces |
| `get()` | the adapter, or `PortNotBoundError` |
| `overriding(fake)` | binds for the length of a `with` block; for tests |

State: unbound, then bound for the life of the process.

## 3. The composition table (`app/bootstrap.py`)

`adapters()` maps every slot to its production adapter. `wire()` binds them, `verify_wired()` fails a start with one missing, and the conformance tests read the same table. The list of ports
is in [`ARCHITECTURE.md`](../../docs/ARCHITECTURE.md), "The ports"; it is not repeated here because it grows.

## 4. Ledger

`LEDGER` in `tests/core/test_architecture_layers.py`: a set of (file, imported module). Empty since the migration ended.

## 5. Access scope (`app/core/security.py`)

`AccessScope`: `tenant`, `kind` (`document` or `memory`), `owner`, `created_after`. (`domains` and `include_untagged` were added by specs/036.)
