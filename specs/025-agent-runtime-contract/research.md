# Research: A Runtime Contract an Agent Platform Can Drive

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Status**: Retrospective, written 2026-12-27. Each entry points to where its evidence was recorded; nothing here was measured again. What was read before the work began is in
[AGENT_PLATFORM_ALIGNMENT_PLAN.md](../../docs/AGENT_PLATFORM_ALIGNMENT_PLAN.md).

## Part 1: the contract (025)

### R1. Is a new event type a breaking change?

**Decision**: one major version, 4.0.0, that declares every new event at once. **Rationale**: measured with oasdiff 1.35.0, a new member of the event union and a new error code are both errors that
need a major version; optional fields pass. **Alternatives considered**: loosening the gate (it would hide the same change in every other document); a major version for each event.
**Evidence**: `plan.md`, "Decisions".

### R2. Where can a tool event be announced from?

**Decision**: the graph's `tools` node. **Rationale**: `astream_events` callbacks carry no call id, and a tool that raises ends no event. **Evidence**: `plan.md`, "The rest of phase 1".

### R3. What identifies a pause?

**Decision**: a digest of the pending calls. **Rationale**: the node that pauses runs again on resume, so a random id would change. **Evidence**: the same.

### R4. How is the contract kept true?

**Decision**: recordings made by the real routes, queue, worker and graph with a scripted model, replayed by tests. **Alternatives considered**: hand-written event lists, which record what we believe is sent.
**Finding**: the first recordings showed an answer appended to itself after a worker died; a turn taken over now says `retry` first. **Evidence**: `plan.md`, "Phase 4".

## Part 2: trusted platforms (026)

### 026-R1. How does a system with its own users call the agent?

**Decision**: the operator registers it and it signs a short-lived token for each user. **Alternatives considered**: an account here for every user of the platform; a tenant and user stated in headers, which would let
anyone who can reach the API be anyone. **Evidence**: `spec.md`, "Why".

### 026-R2. Can the sign-in server issue such a token instead?

**Finding** (a throwaway Casdoor 4.24.0): a machine token says `owner: admin` whatever organization the client belongs to, so it must not be accepted as a tenant. **Evidence**: `plan.md`, "Later".

### 026-R3. What was wrong in the design?

**Finding**: a tenant with no wallet is never gated by the credit gate, so a platform's tenant is bounded by the app's spend caps only; and FastAPI reads the first of a repeated `X-Domain`, so the door
refuses a second one. **Evidence**: `plan.md`, "Checked while building".

## Part 3: the Paperclip adapter (027)

### 027-R1. What does Paperclip guarantee about a card?

**Finding**: read from its source at commit `bc98abda`; the table is in `plan.md`, "Read from Paperclip's source". A card can be resolved by an agent relaying a reply, or by Paperclip itself, so the adapter
reads who resolved it.

### 027-R2. Why TypeScript?

**Decision**: Paperclip loads Node modules into its server. **Alternatives considered**: a Python process behind its `http` adapter, which gives no run token, no cards and no result.
**Evidence**: `plan.md`, "Complexity Tracking".

### Not verified

The adapter ran against this repository's real front door and API with a stand-in for Paperclip, never against a real Paperclip server.
