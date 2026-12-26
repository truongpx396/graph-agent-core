# Implementation Plan: Ports and Adapters

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contract**: [contracts/dependency-rule.md](contracts/dependency-rule.md) · **Tasks**: [tasks.md](tasks.md)

**Status**: Retrospective, written 2026-12-27 from PR #220 and [`ARCHITECTURE.md`](../../docs/ARCHITECTURE.md). The constitution check is the original text, moved from `spec.md`.

## Summary

Measure the violations, write the rule as a test that starts with them listed, then remove them one port family at a time until the list is empty. The SQL and HTTP move verbatim, so
the change is about who may name whom, not about what any query does.

## Technical Context

| | |
|---|---|
| Language | Python 3.13; `Protocol` for a port, a small generic `Slot` for its binding |
| Scale | 40 violations in 26 files at the start; 17 port modules and 24 ports at the end of the PR |
| Testing | an import scan over the syntax tree; Protocol conformance for every adapter and fake |
| Constraint | behaviour unchanged: every fail-open and fail-closed choice and every degrade counter stays where it was |

## Constitution check

| Principle | How it holds |
|---|---|
| **I. Tenant isolation** | `Policy.lower` returns a store-neutral `AccessScope`; `DocumentIndex.search` cannot be called without one; the unscoped skills lookup is a separate, named `search_catalog`. The Qdrant filter is built in one function (`scope_filter`) pinned condition by condition and against the real policy. Every repository method still takes the tenant. The real-Qdrant isolation proof is in the integration tier (not run here: see below). |
| **II. Mandatory approval** | Untouched: no tool, tier or gate moved. The tools keep `idempotent()`, `ctx_or_refuse` and their capability declarations. |
| **IV. Exactly-once** | `ToolCallLedger` keeps the atomic `INSERT ... ON CONFLICT DO NOTHING RETURNING` claim, moved verbatim; the row-level `tool_call_id UNIQUE` writes are the domain stores' and untouched; Ecorp's deterministic point id stays in the use case (`tool_call_point_id`). |
| **V. Bounded, observable failure** | Every degrade path keeps its counter: the policy stayed in `app/agent/cost/` and the kernel, and only the statements moved. |
| **VI. Untrusted content** | Framing, scrubbing and the SSRF guard stayed with the tools and the transports; a store driver's error text still never reaches a prompt (`register_store_error`). |
| **VII. Test discipline** | The default suite is still hermetic. The SQL-shape tests were retargeted at the adapters, the isolation tests now assert the scope, and the scanners have tests that make them fail. |

## Project Structure

As the PR left it, with today's paths (the inbound and outbound split came later, #241 to #248):

```text
app/ports/slot.py                     # Slot, PortNotBoundError
app/ports/outbound/                   # one module per port family
app/domains/<module>/ports.py         # a business module's own repository port
app/adapters/outbound/<technology>/   # the implementations
app/bootstrap.py                      # adapters(): the one table; wire(); verify_wired()
tests/core/test_architecture_layers.py, test_entrypoints_wire.py, test_bootstrap.py
tests/fakes/                          # fakes, and conformance.py
```

**Structure Decision**: a slot read at call time, not an argument threaded through every call: the code was module-level functions called from graph nodes, tools and CLIs, and the
repository already had that idiom for billing. The graph's own clients keep their constructor injection (`GraphDeps`).

## Delivery

One PR, as ten commits: eight slices (foundation and cost; sessions, ledger, checkpointer and the domain catalog; retrieval and `AccessScope`; the LLM and the ML service; the domains'
outward calls; the repositories; the wiring; the docs), then two repairs. 218 files, +4,252/-1,705, over the size guidance because the owner asked for a single PR.

## Complexity Tracking

| Accepted | Why |
|---|---|
| A module-level registry of slots | constructor injection everywhere would have changed the signature of every tool and node |
| A domain's `store.py` is an adapter inside the domain's own folder | the module stays whole; a glob in the test says which files are adapters |
