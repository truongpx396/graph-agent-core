# Feature Specification: A Runtime Contract an Agent Platform Can Drive

**Feature Branches**: `feat/runtime-status-event` (step 1, #317), `feat/runtime-tool-approval-usage` (the rest of phase 1, #318), `feat/web-agent-work` (phase 2, #319 on), `feat/trusted-platforms`
(#327, #328), `feat/paperclip-adapter` (#334)

**Created**: 2026-11-28 (025), 2026-11-29 (026), 2026-12-01 (027)

**Covers**: specs/025, specs/026 and specs/027: the contract a platform drives, how a platform with its own users is let in, and the first adapter written against both. Ids of 026 and 027 carry
their number (`026-FR-003`); an id without one is 025's ([how grouped specs work](../README.md#grouped-specs)).

| Part | Status | Input |
|---|---|---|
| 1. The contract (025) | below | below |
| 2. Trusted platforms (026) | Built 2026-11-30 (rewritten that day). The exact rules: [contracts/platform-token.md](contracts/platform-token.md) | "when integration with other platform, the traffic would go directly to agent's apis (with knowned tenant/users)"; "the platforms have its own users"; "let it to be able to approve too by default too as it operates on its own tenant/user data any way" |
| 3. The Paperclip adapter (027) | Built 2026-12-01 in `integrations/paperclip/`. Not run against a real Paperclip server | "first option and build the Paperclip adapter in this repo". The first option, as offered: only the Paperclip run's responsible user may approve; the adapter acts for that user and passes an approval on only if that same person accepted the card; no change to the runtime |

**Status**: Phases 1 to 3 (the contract, the web UI, discovery) and the integration guide are built. The run API with callbacks waits for a consumer; [tasks.md](tasks.md) says what is left.

**Input**: "pls apply this plan": [AGENT_PLATFORM_ALIGNMENT_PLAN.md](../../docs/AGENT_PLATFORM_ALIGNMENT_PLAN.md), Parts A and C, with Part B's web UI work as later phases.

## Why

Almost everything a good agent UI or an agent platform needs is a fact the runtime already knows and does not send: whether a worker has taken the turn, which tier a tool is, what a call did, what the turn cost. Each client would otherwise guess, and guess differently.

**The stance: the runtime publishes facts, every client renders them.** The web UI, the Telegram bot, the CLI and any platform read one event vocabulary. No client computes risk, labels or state of its own.

### Trusted platforms (026)

Today every caller needs an account on this deployment's sign-in server. A platform with its own users cannot use the agent without creating an account for each of them here.

Letting it call the API and state a tenant and user in headers would let anyone who can reach the API be anyone. Instead, an operator **registers** the platform once; the platform then signs for its own users, and the front door checks the signature.

### The Paperclip adapter (027)

Paperclip runs its agents through adapters. With one for this runtime, a Paperclip company can give a task to one of these agents and approve its
writes in Paperclip, without accounts here for its people (specs/026).

## User Scenarios & Testing

### User Story 1 - "Waiting for a worker" is not "thinking" (Priority: P1)

A person who sent a message, or a platform that admitted a job, can tell whether anything has picked it up.

**Independent Test**: with no worker running, a turn's stream says it is queued and never that it started; with one running, it says started before any text.

1. **Given** no worker serves the domain, **When** a turn is sent, **Then** the stream says `queued` and ends with `worker_unreachable` after the first-response deadline.
2. **Given** a worker is free, **When** a turn is sent or an approval is answered, **Then** the stream says `queued`, then `started`, before any other event.
3. **Given** a person presses stop as soon as the stream says `started`, **Then** the turn stops.
4. **Given** a person presses stop while the turn is still queued, **Then** nothing of it runs when a worker takes it.

### User Story 2 - A decision is about exactly what was shown (Priority: P1)

An approval names the action, its effect, its target and whether it can be undone, and approving it cannot approve anything else.

**Independent Test**: answer a pause with the id of an earlier pause and see it refused with nothing run.

1. **Given** a paused turn, **When** the request is shown, **Then** it has a title, an effect in words, a tier and whether it is reversible; an action that cannot say is shown as not reversible.
2. **Given** a double click, an old tab or a replayed Telegram button, **When** it answers a pause that has been replaced, **Then** it is refused (`approval_superseded`) and the current pause stays.
3. **Given** a reloaded page, **When** it reads the pending approval, **Then** it gets the same request and id.

### User Story 3 - What the agent did, in words (Priority: P2)

Each tool call can be followed from start to end: a label, its tier, whether it worked or was refused, how long it took, and one line of result.

**Independent Test**: two parallel calls of one tool are paired correctly by their call ids.

### User Story 4 - Cost and kind of failure (Priority: P2)

Each turn says which model answered and what it used; a refusal by policy or budget reads differently from a failure.

**Independent Test**: a turn on an unpriced model reports its cost as unknown, not zero; a budget refusal is marked `blocked`.

### User Story 5 - A platform discovers and drives the runtime (Priority: P3)

A platform asks what this runtime can do, runs a turn that may only read, and lists everything waiting for a person.

**Independent Test**: the runtime card lists each domain's tools with their tiers and reports `steer: false`; a read-only turn is never offered a tool that writes.

### User Story 6 - The integration stays true (Priority: P3)

A platform adapter is written against recorded turns and one guide, and a change that alters a sequence fails a test.

### Edge Cases

- A worker crashes and the job is run again: `started` appears again on the same stream.
- A conversation is busy: the stream says `queued`, then `thread_busy`, and never `started`.
- A client reconnects having seen only `queued`: the wait for a worker is still bounded.
- A worker older than the API runs the job (rolling deploy): it sends no `started`, and its first event counts as one.
- A client written before an event type existed: it ignores a `type` it does not know.

### User Story 026-1 - A platform's user needs no account here (Priority: P1)

**Independent Test**: register a platform with a test key and run a turn for a user this deployment has never seen.

1. **Given** a registered platform, **When** it sends a request signed for one of its users, **Then** the turn runs as that tenant and user of that platform.
2. **Given** a request that is unsigned, signed with another key, expired, or naming a tenant the platform was not registered for, **Then** it is refused and nothing runs.

### User Story 026-2 - The platform's user approves in the platform (Priority: P1)

1. **Given** a paused turn, **When** the platform sends the user's answer, **Then** it is applied: approval is allowed by default.
2. **Given** a platform registered with approval switched off, **When** it answers a pause, **Then** it is refused; it can still cancel.

### User Story 026-3 - A platform reaches only its own data (Priority: P1)

1. **Given** two platforms and the deployment's own tenants, **When** one platform sends any request, **Then** it can never read or change what belongs to another or to the deployment's own people, even if the names are the same.
2. **Given** a domain the platform was not given, **When** it names it, **Then** it is refused.

### User Story 026-4 - The operator stays in control (Priority: P2)

1. **Given** a registered platform, **When** the operator removes it, **Then** every request it signs is refused.
2. **Given** a platform sending too much, **Then** it is limited as a whole, and for each of its tenants and users.
3. **Given** one of its users is blocked, **Then** that user is refused however recently the platform signed for them.

### Edge Cases (026)

- The same user id on two platforms, or on a platform and here, is two different people.
- A platform's users cannot sign in to this web page: their approvals come only through the platform.
- A platform with nobody to ask (a schedule, a routine) must ask for `unattended`, which declines.
- A platform replaces its key.

### User Story 027-1 - A task is answered (Priority: P1)

1. **Given** an agent of this type assigned to a task, **When** Paperclip runs it, **Then** the task is sent to the runtime as the run's responsible
   user and the answer appears on the task.
2. **Given** a later comment, **When** the agent runs again, **Then** only what is new is sent, in the same conversation.

### User Story 027-2 - A write waits for the person it is for (Priority: P1)

1. **Given** a turn that pauses, **Then** a card on the task says what would happen and only the responsible user can answer it.
2. **Given** that user accepts or declines, **Then** the answer is passed to the runtime, as that user.
3. **Given** anyone else's answer, an answer an agent relayed, or one Paperclip made itself, **Then** nothing is passed on.
4. **Given** an accepted card that does not say what is waiting, **Then** nothing is passed on and a new card is raised.

### User Story 027-3 - A company reaches only its own tenant (Priority: P1)

1. **Given** two companies on one Paperclip, **Then** each acts in the one tenant the host's operator gave it, whatever an agent's settings say.

## Requirements

### Functional Requirements

**Contract**

- **FR-001**: Every client reads the same events, described by the committed OpenAPI document. A client ignores an event `type` or an error `code` it does not know.
- **FR-002**: Version 4.0.0 declares every new event type (`status`, `usage`, `system_note`) and the new error code (`approval_superseded`) at once. Later phases add only optional fields and new routes.
- **FR-003**: Free text the runtime adds to a stream (labels, summaries, effects) has a length cap and is scrubbed of credentials.
- **FR-004**: A value the runtime cannot determine is null, never zero.

**Status (story 1)**

- **FR-010**: A turn or an approval answer says `queued` when it is accepted. It is written together with the job, so it exists only if the job does and precedes everything a worker writes.
- **FR-011**: The worker that takes the job says `started` before anything runs, with the time and an opaque worker label that names no host.
- **FR-012**: `worker_unreachable` is measured from the absence of a worker's event, not of any event, also when a client reads on from a position.
- **FR-013**: A cancel has no status: it is a control request, answered by its outcome.

**Approvals (story 2)**

- **FR-020**: A pause carries one item per call (call id, tier, title, effect, target, who sees it, reversible) and an id of that pause.
- **FR-021**: A resume that names a stale or unknown id is refused and runs nothing. A resume that names none still works, for older clients.
- **FR-022**: Approval stays all-or-nothing, and there is no "edit" until the runtime can honour one.

**Tools, usage and errors (stories 3 and 4)**

- **FR-030**: Tool events carry the call id, label, tier, outcome (`ok`, `error`, `refused`), duration and an optional summary.
- **FR-031**: A usage event before `done` reports model, route, tokens, cost and model calls, subagents included.
- **FR-032**: Errors and refused tool calls say their kind: `blocked`, `failed` or `lost`.

**Discovery and control (story 5)**

- **FR-040**: `GET /v1/runtime` describes the domains, their tools and tiers, and what the runtime supports, including what it does not.
- **FR-041**: A `read_only` request flag offers the model only read-only tools. Request flags can only make a turn stricter.
- **FR-042**: `GET /chat/approvals` lists the caller's own pending approvals, scoped to tenant, person and domain.

**Never**

- **FR-050**: No auto-approve, "allow for this session" or full-access mode for a mutating or outward tool. *Superseded in part by specs/028: a narrow autonomous mode for listed `mutating` tools. Outward tools and session or full-access modes stay excluded.*
- **FR-051**: No caller-settable tenant or "on behalf of" field.

### Key Entities

- **Status**: where a job is (queued, started), when, and which worker.
- **Approval request**: one pause: its id and its items.
- **Runtime card**: the static description a platform reads before it drives the runtime.

### Functional Requirements: trusted platforms (026)

- **026-FR-001**: The front door MUST accept a request carrying a short-lived (at most 5 minutes) token signed by a registered platform and addressed to this deployment.
- **026-FR-002**: The tenant MUST be one the registration lists. Tenant and user MUST be marked with the platform's name, so they can never equal a native one or another platform's.
- **026-FR-003**: Platform traffic MUST pass the front door like any other. The API MUST NOT accept a caller's own statement of who it is.
- **026-FR-004**: A platform MUST be able to approve and decline by default. A registration MAY switch this off.
- **026-FR-005**: A platform MUST reach only the domains its registration lists. The operations domain is not among the defaults.
- **026-FR-006**: Rate limits MUST apply for each of its tenants and users, and for the platform as a whole. Spend limits apply for each tenant.
- **026-FR-007**: Removing a registration MUST end the platform's access. An operator MUST be able to block one of its users until unblocking them.
- **026-FR-008**: Every approval answer MUST be recorded with the tenant and user, which name the platform.
- **026-FR-009**: With no platform registered, behaviour MUST be unchanged.
- **026-FR-010**: The integration guide MUST say what a platform promises: a person made every approval it sends.

### Key Entities (026)

- **Platform registration**: name, public key, tenants, domains, whether it may approve, limits.
- **Platform token**: who the platform says is calling: tenant, user, when it expires.

### Functional Requirements: the Paperclip adapter (027)

- **027-FR-001** The server's address, the platform's key and each company's tenant and domains MUST come from a file only the host's operator writes,
  never from an agent's settings.
- **027-FR-002** Every request MUST be signed for the run's responsible user. With none, nothing is sent.
- **027-FR-003** An answer MUST be passed on only when the card is this agent's, its addressee resolved it themself, it is the newest card of that pause,
  it says what is waiting, and the pause it names still waits.
- **027-FR-004** An approval answer MUST NOT be sent twice by the adapter.
- **027-FR-005** Where no person can be asked (`approvals: unattended`; Paperclip without sign-in, unless the operator allows it), turns MUST be sent
  `unattended`.
- **027-FR-006** A task MUST NOT be closed while another pause on it waits for its card.
- **027-FR-007** Nothing the model wrote may be rendered by Paperclip in a way that fetches without a click, and what a card shows to be approved MUST
  be shown as plain text.
- **027-FR-008** A stop from Paperclip, or the run's time limit, MUST stop the turn in the runtime.
- **027-FR-009** No key or token may reach a log, a result or an error message.

## Success Criteria

- **SC-001**: With no worker running, a client can say "waiting to start" instead of showing work in progress, for the whole wait.
- **SC-002**: No approval can be applied to a request other than the one shown.
- **SC-003**: A platform adapter needs no knowledge of this codebase beyond the OpenAPI document, the runtime card and the integration guide.
- **SC-004**: The web UI shows no tool identifier or raw JSON by default.

### Trusted platforms (026)

- **026-SC-001**: A platform's first turn needs one registration and no account created here.
- **026-SC-002**: No request a platform signs is ever served as a tenant it was not registered for.
- **026-SC-003**: A removed platform is refused after one restart of the front door.
- **026-SC-004**: With no registration, every existing test passes unchanged.

### The Paperclip adapter (027)

- A task that needs one write is finished with one answer from the person on one card.
- No test can make the adapter pass on an answer 027-FR-003 refuses.

## Assumptions

- Discovery is at `GET /v1/runtime` (versioned), not `/.well-known/`.
- The first integration target is the owner's own platform; its adapter lives in that platform's repository.
- The web UI work is built in `web/` ([specs/023](../023-web-client/plan.md)), not in the page the plan first named.
- A run API with callbacks (the plan's A9) waits for a consumer that needs it.

### Trusted platforms (026)

- A platform can keep a private key and sign tokens with it.
- The operator trusts a platform it registers to ask a person before approving.
- A platform's tenants are new and empty here: they see none of the deployment's data.

### The Paperclip adapter (027)

- The task is assigned to the agent, so that a card's answer wakes it.
- Paperclip is trusted to record who answered a card. Everything on the host that runs as its server's user is trusted too: it can read the key.

## Not included

- Steering a running turn and queued follow-ups: reported as unsupported.
- A task board, run timeline or org chart: those belong in the platform.
- A queue position: the server sends none.

### Trusted platforms (026)

- Platforms acting for people who already have accounts here ([plan.md](plan.md), "Later").
- Letting a platform work inside one of the deployment's own tenants.
- A way for a platform's users to sign in to this web page.

### The Paperclip adapter (027)

Multica; Paperclip's own tools for the agent; attachments; a change to the runtime's API.
