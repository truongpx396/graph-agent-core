# Research: The Web UI as a React Application

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Status**: Retrospective, written 2026-12-27 from the plan, PRs #291 and #292, and `web/README.md`. Where no rejected alternative was recorded, the entry says so.

### R1. Rewrite, or split the page into native modules?

**Decision**: a TypeScript application with its own toolchain. **Rationale**: the single file could not be type-checked or unit-tested, and the planned interface needs components.
**Alternatives considered**: native ES modules, which stay free of a build but give no types and no component tests and keep the hand-written Markdown renderer.
**Evidence**: `plan.md`, "Complexity Tracking".

### R2. Where do the types come from?

**Decision**: generated from `openapi.json` by `openapi-typescript`, and checked in CI. **Rationale**: a copied type drifts in silence. **Limit found**: `system_note` is sent by the stream but was
missing from the document, and adding it counted as a breaking change, so it was typed by hand. **Evidence**: `plan.md`, decision 3; `web/src/shared/api/contract.test.ts`.

### R3. How is Markdown rendered?

**Decision**: `react-markdown`, raw HTML not parsed, images shown as links. **Rationale**: the reason for writing a renderer by hand (no CDN, no copy nobody can verify) does not apply to a
locked dependency. **Evidence**: `plan.md`, decision 4; `web/src/features/chat/ui/Markdown.test.tsx`.

### R4. How is state held?

**Decision**: what the API can be asked again lives in TanStack Query; the live turn is a Zustand store around a pure reducer. **Rationale**: the event vocabulary can then be tested without a browser.
**Alternatives considered**: none recorded. **Evidence**: `plan.md`, decision 2; `web/src/features/chat/model/`.

### R5. What did the old page get wrong?

**Finding**: reading its script turned up seven faults, each in state shared between handlers. Each has a test. **Evidence**: `plan.md`, "Where it behaves differently from the old page".

### R6. How does the image get the built files?

**Decision** (phase 2): a Node build stage in the app's image. **Alternatives considered**: committing `web/dist`, which puts generated code in review. **Later**: the client got an image and a
container of its own (#315; RUNTIME_PATTERNS.md 116), and the app's image no longer builds it.

### R7. How new may a dependency be?

**Decision**: at least two weeks old, the same cooldown as Dependabot. **Evidence**: `plan.md`, decision 6.

### Not verified at the time

Sign-in against a real Casdoor, a rolling replacement of replicas, and any browser but Chromium. The sign-in was run later, for one tenant.
