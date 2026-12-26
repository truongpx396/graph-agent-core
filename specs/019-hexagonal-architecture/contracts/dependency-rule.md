# Contract: The Dependency Rule

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/ports/slot.py`, `app/bootstrap.py`. Tests: `tests/core/test_architecture_layers.py`, `test_entrypoints_wire.py`, `test_bootstrap.py`,
`tests/fakes/test_fakes.py`. The reasoning is in [`ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md).

## What a module may import

See the rings in the data model. In one line: the application names ports, adapters implement them, and only `app/bootstrap.py` names both.

## What a port promises

- It is a `Protocol` with plain data; no type of a driver or a client appears in it.
- It has one `Slot`, made at module level beside it, read with `.get()` at the moment of use and never kept.
- Where a constitution principle rests on it, its docstring says so (tenant scope, the exactly-once claim, a store's error text).

## Adding one

1. The Protocol and its `Slot` in `app/ports/outbound/`.
2. The adapter in `app/adapters/outbound/<technology>/`.
3. One entry in `adapters()`.
4. A fake in `tests/fakes/`, held to the Protocol by the conformance test.

## Adding a process

Call `wire()` before anything else. An exempt entrypoint is listed in `tests/core/test_entrypoints_wire.py` with its reason.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | The application imports no infrastructure client and no adapter, nested imports included | `test_architecture_layers.py` |
| 2 | The ledger only shrinks, and is empty | the same |
| 3 | An unbound port raises and never defaults | `test_bootstrap.py` |
| 4 | Every entrypoint wires | `test_entrypoints_wire.py` |
| 5 | An adapter and a fake satisfy the same Protocol | `test_bootstrap.py`, `tests/fakes/test_fakes.py` |
