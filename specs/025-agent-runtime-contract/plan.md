# Implementation Plan: A Runtime Contract an Agent Platform Can Drive

**Spec**: [spec.md](spec.md) · **Source**: [AGENT_PLATFORM_ALIGNMENT_PLAN.md](../../docs/AGENT_PLATFORM_ALIGNMENT_PLAN.md), which has the shapes of each event and the phase table. Part 1 records only
what changed or was decided since. · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Research**: [research.md](research.md) · **Tasks**: [tasks.md](tasks.md)

## Part 1: the contract (025)

### Decisions (2026-11-28)

| Question | Decision | Why |
|---|---|---|
| The plan says every change is additive and a minor version | **One major version, 4.0.0**, declaring `status`, `usage`, `system_note` and `approval_superseded` at once | Measured with oasdiff 1.35.0: a new member of the event union is `response-property-one-of-added` and a new error code is `response-property-enum-value-added`, both errors that need a major version. Optional fields pass. Loosening the gate would have hidden the same change in every other document |
| `usage` and `approval_superseded` are declared before they are sent | Accepted | The alternative is a second and third major version |
| Open vocabularies | `status.state` and `usage.route` are strings with `x-extensible-enum`, not enums | A value added to a response enum is another major version |
| Spec number | 025 | 024 was taken by distributed tracing after the plan was written |
| Delivery | One PR at a time, reviewed and merged before the next | |

### Step 1: the contract and the `status` event

- **Models** (`api/events.py`): `StatusEvent`, `UsageEvent`, `SystemNoteEvent`. `system_note` has been sent since pattern 16 and was never in the document.
- **Producer** (`outbound/redis/queue.py`): a turn or resume writes the job, its owner and `queued` in one `MULTI`. A worker cannot read the job before the transaction applies, so `queued` is always first, and a refused write leaves neither.
- **Worker** (`inbound/workers/agent_worker.py`): `started` is published after the stale cancel flag is cleared, never before: a client may press stop as soon as it is told, and a later clear would erase that.
- **Worker label**: `w-<random>`, the suffix of the consumer name without the host name, which a caller must not learn (pattern 30).
- **Deadline** (`queue.py::read_results_from`): ends at the first event that is not `queued`. A reader resuming from a position asks the stream whether a worker ever wrote to it: before this change no position existed until a worker had written one.
- **Channels**: all three ignore a type they do not know. The door now says the connection was lost, not that nothing was sent, once the API has answered with an event.

### The rest of phase 1

| Decision | Why |
|---|---|
| Tool events are announced by the `tools` node (`graph/tool_node.py`), not read from `astream_events` | Its tool callbacks carry no call id, and a raising tool ends no event |
| `ToolDisplay` in a `display.py` per domain, on the `DomainPlugin` port | Beside the tools, which are already large files; the plan's `(tier, label)` tuple would have changed every reader of the capabilities |
| `approval_id` is a digest of the pending calls, not a random id | The pausing node runs again on resume |
| A resume with no id answers the pause the worker first found for that job | A reclaimed resume could otherwise approve a later pause (Principle II) |
| `usage` is summed from a new `State.turn_usage` | It must span a pause; the running totals cannot say "unknown". No `STATE_SCHEMA_VERSION` bump: an old checkpoint resumes with an empty list |
| `details.kind` is added in `ErrorEnvelope.to_dict` | One place. Not on `cancelled`, nor on the four codes the front door also answers |
| A stop holds the time it was pressed; the worker compares it with the job's `enqueued_at` | Both are the API's clock, and the order survives a reclaimed job |

Reversibility is reported as `false` for every write: this app has no tool that undoes one.

### Phase 2, the web UI

One pull request at the owner's request. What the page does is RUNTIME_PATTERNS.md 121; the rules are `web/DESIGN.md`.

| Where it differs from the source plan | Why |
|---|---|
| "Waiting to start" after 10 s | The server's own wait for a worker is 30 s, so a 30 s threshold would never show |
| Enter approves and Esc declines only while the card has the focus, and the card never takes it | A global shortcut would approve a write for someone typing |
| No queue position | The server sends none |
| The session total covers the turns answered in this tab | History replays text only |
| The "Try asking" tags still name tools | They exist to show which tool a question should reach |
| The guard is `web/src/test/design.test.ts`: no raw colours, no tool identifier outside the card's Technical details | The other rules are for review |

The browser tests' failure report no longer has the arguments of a call that needed no approval: the page no longer holds them.

### Phase 3, discovery

One pull request at the owner's request. Patterns 122 (read-only) and 123 (the card and the approvals list).

| Decision | Why |
|---|---|
| `read_only` binds a second model client and routing judges calls against the same set | Binding alone is words to a model; a call it invents must not reach approval or the tools node |
| `GET /v1/runtime` needs a caller | It names every tool |
| `GET /chat/approvals` reads the checkpoints of conversations marked in `chat_sessions.approval_waiting` (`postgres-init/27`), a follow-up to phase 3 | The first version read the 50 most recently active and missed a pause behind them. The mark may say "waiting" when nothing is, never the reverse, so the checkpoint stays the record |
| `?domain=*` on `GET /chat/sessions` too | B7 groups the sidebar by domain |
| The sidebar keeps its age groups for the current domain, with the other domains folded below | Grouping by domain alone would drop what was there |
| The example questions stay in the page, keyed by domain id | They are checked against the router and the tools (`make route-suggestions`); an unknown domain simply has none |
| Notifications are asked for by a button | A page that asks on load is refused for good |

### Phase 4, integration

One pull request. Pattern 124. The run API (A9) is not built: nothing needs it yet.

| Decision | Why |
|---|---|
| Recordings come from the real routes, queue, worker and graph, over an in-memory Redis, with a scripted model | Hand-written event lists would record what we believe is sent |
| Volatile values are replaced with fixed ones of the same shape | A recording stays valid against the document, so an adapter can replay it |
| The guide's adapter is executed by a test | The source plan's sketch ignored `retry`, which would have shown rejected text |
| The platform "as itself" is an ordinary user, not a client-credentials token | The `api-<tenant>` clients have no such grant, and what its token would carry is unchecked (differs from the source plan's C3) |
| `retry` before a reclaimed turn's continuation | The recordings showed the answer appended to itself |

Constitution check: no tool or tier changes; nothing approves (II). The guide states that the runtime cannot tell a person's approval from a platform's holding that person's token. Recordings hold invented data only.

### Later steps

As the source plan's section 8, with these differences: every PR after step 1 is a minor version (phase 1 ends at 4.1.0, and phase 2 changes no contract); the web phases target `web/` (a `web/DESIGN.md` and a vitest guard replace the `static/` ones, and the ES-module split no longer applies).

### Constitution Check

- **I, tenant isolation**: step 1 adds no read path; the stream's owner check is unchanged. The runtime card and `/chat/approvals` (later) are scoped to the caller.
- **II, mandatory approval**: nothing approves. Later flags (`read_only`) only restrict; `approval_id` narrows what an approval applies to.
- **III, fixed tools**: no tool changes in step 1. Tool display metadata (later) is code beside each tool, never model output.
- **IV, exactly-once**: no write tool is added. `queued` is part of the publish transaction, so a failed publish leaves nothing to dedupe. `approval_id` (later) makes a resume single-use for one pause.
- **V, bounded and observable**: the first-response deadline now also covers a reader that saw only `queued`. A failed `started` write fails the job before anything runs, as any publish failure does.
- **VI, untrusted content**: status carries no outside text. Later labels and summaries are capped and scrubbed.
- **VII, tests**: hermetic tests for the order, the deadline and the stop race; the real-Redis tier for the transaction.
- **VIII, docs**: RUNTIME_PATTERNS.md 117, the turn and approval diagrams, README.

## Part 2: trusted platforms (026)

Built 2026-11-30 in one pull request; [contracts/platform-token.md](contracts/platform-token.md) holds the exact rules.

### How a request travels

```
Platform ── signs a token with its private key ──▶ Caddy ──▶ front door ──▶ API
                                                          checks it against the     trusts only what the
                                                          platform's registration   front door signs (as today)
```

No account here, no sign-in server in the path, no secret shared.

### What changes

| Part | Change |
|---|---|
| Front door (Go) | Accepts a second kind of token. A token whose `iss` names a registration is verified with that platform's public key (RS256), then: addressed to this API, expires within 5 minutes, tenant listed. The identity it signs for the API carries the platform-marked tenant and user. It also checks the domain (`X-Domain`; absent means `ecorp`), the approval switch (on `POST /chat/resume`) and a limit for the platform as a whole |
| Registry | A file the front door reads at start |
| API | One log line for each approval answer. Nothing else: it already trusts only the identity the front door signs |
| Docs | The guide's identity section, a pattern in ACCESS_PATTERNS.md, the shared token test vectors |

A registration, and the claims of a token it signs:

```json
{"name": "acme-crm", "public_key_file": "acme-crm.pem", "tenants": ["north", "south"], "domains": ["support", "sales"], "approve": true, "per_minute": 120}
```
```json
{"iss": "acme-crm", "aud": "https://api.example.com", "tenant": "north", "sub": "alice", "iat": 1795900000, "exp": 1795900300}
```

**Blocking one user** needs something new. `authlimit revoke` voids only tokens signed before it, and a platform signs a new one for each request, so the build adds a block that stays until it is removed.

### Approval is on by default

The reason is that a platform acts on its own tenants' data. What that does and does not cover:

| Reached by an approved or automatic call | Whose |
|---|---|
| Conversations, memories, documents, support tickets, CRM records, sandboxes | The platform's own tenant |
| `ops` domain: the incident log and the deployment's metrics | **The whole deployment.** Not offered to a platform unless listed |
| Team channel: a support escalation, a sales handoff | **Yours.** The message starts with the tenant, so it names the platform |
| Web fetches and searches, model calls | Your network and your bill: bounded by the limits and the tenant spend caps |

Tenants are listed one by one, so a platform cannot create tenants to get past a per-tenant spend cap.

**What you are trusting.** The pause still happens, but its answer comes from the platform, and nothing proves a person gave it. The constitution (II) says an unattended caller must never approve. So the build amended it (2.0.0): a registered platform's answer stands for its user's, on the condition in 026-FR-010, with `unattended` where there is nobody to ask.

### Decisions taken here (change any)

| Question | Chosen |
|---|---|
| Approval by default | Yes (asked for) |
| `ops` for platforms | Off unless listed |
| Support escalation and sales handoff to your team channel | Allowed |
| Which tenants | Listed in the registration; no wildcard |
| Where the key comes from | A public key file. A key URL the door fetches can follow |

### Checked while building

- **Caddy passes `X-Domain` to the door**, repeated ones included (run through a real Caddy with the shared routing). FastAPI reads the *first* of a repeated header, so the door refuses a second one for a platform.
- **The separator is `~`**: allowed in no platform name, tenant or user, and refused in a sign-in token while a platform is registered.
- **The assumption about credits was wrong.** A tenant with *no* wallet is never gated (`credit_billing/admission.py`), so a platform's new tenant is bounded by the app's spend caps only, or by a wallet the operator opens. The guide says so.
- **Added while building:** a platform's request on a route the table does not list is refused, because the domain and approval checks cannot be applied to it.

### Later: platforms acting for people who have accounts here

Not needed for platforms with their own users. Measured on a throwaway Casdoor 4.24.0 for it: a client cannot issue a permission it does not declare, so such a platform can be given a sign-in that runs turns and cannot approve; and a machine (client-credentials) token says `owner: admin` whatever organization the client belongs to, so it must not be accepted as a tenant (it is refused today, on the audience).

### Constitution check

- **I, tenant isolation**: the tenant comes from a signed token of a registered platform, restricted to its list and marked with its name; anything else is refused.
- **II, mandatory approval**: no pause is skipped; who may answer one widens, by the amendment above.
- **V, observable**: refusals counted by reason, approval answers logged.
- **VII, tests**: the shared token vectors gain platform cases, held by both languages.
- **VIII, honest gaps**: the table above goes into the guide.

## Part 3: the Paperclip adapter (027)

Setup and limits: [integrations/paperclip/README.md](../../integrations/paperclip/README.md).

### Where it sits

```
Paperclip server ─ loads ─▶ adapter ── signs for the responsible user ──▶ Caddy ──▶ front door ──▶ API
        ▲                      │
        └── cards, status ─────┘   (Paperclip's API, with the run's own token)
```

It is a client of two HTTP APIs: this runtime's ([openapi.json](../../openapi.json), [docs/INTEGRATION.md](../../docs/INTEGRATION.md), the token in
[specs/026](../025-agent-runtime-contract/contracts/platform-token.md)) and Paperclip's. No new contract, and no change to the runtime.

### One run

1. No task: nothing to do.
2. With `approvals: ask`, read the task's cards. Where a card's addressee answered it and its pause still waits, send that answer to `/chat/resume`
   signed as them, and report the result.
3. Otherwise act as the responsible user. A pause of theirs that waits: make sure its card is there. Else send what is new, as one turn with the
   run's id as `replay_key`.
4. A pause becomes a card. An answer becomes the task's comment and status.

The conversation id is a digest of company, agent, task, person and domain, so no two people ever share one.

### A card

`request_confirmation`, `resolverPolicy: human_only`, addressed to the person, waking the assignee. Its idempotency key is
`gac:v1:<approval_id>:<run id>:<user>`. The runtime's `approval_id` is a digest of exactly the calls and arguments, and the adapter rebuilds the card
from the waiting pause before passing an answer on, so what was accepted is what runs.

### Read from Paperclip's source (commit bc98abda)

| Fact | Consequence |
|---|---|
| A new confirmation card expires the same agent's older pending ones on the task | One waiting card per task and agent |
| No card can be answered on a closed task | 027-FR-006 |
| Only the addressee can resolve a card; an agent can relay a person's reply, marked with the agent's id | 027-FR-003 reads both fields |
| A card mentioning merged pull requests can be accepted by Paperclip itself, with no user | Refused: no resolving user |
| Comments render remote images | Image syntax is broken before posting |
| In local trusted mode every unauthenticated caller is `local-board` | 027-FR-005 |

### Choices (change any)

| Question | Chosen |
|---|---|
| Where the connection settings live | The operator's file (027-FR-001), not the agent's settings |
| A language | TypeScript, because Paperclip loads Node modules into its server |
| Dependencies at run time | None: Node's `fetch` and `crypto`. Paperclip's types are a development dependency |
| A waiting pause that can no longer be answered | Cancelled, and said so |

### Constitution check

- **I, tenant isolation**: the tenant is the operator's, by company; the conversation id includes company and person; the front door enforces the
  registration's list.
- **II, mandatory approval**: no pause is skipped. The adapter is the "registered platform delivering the answer of the user it signed for": 027-FR-003
  and 027-FR-005 are how it keeps that promise. The promise holds only while nothing else on the host can read the key; the README says so first.
- **III**: no tool is added.
- **IV, exactly once**: the turn carries a `replay_key`; an answer is never re-sent (027-FR-004); the runtime's own guard covers a repeated call.
- **V, bounded and observable**: a time limit that stops the turn, retries bounded, failures classed for Paperclip (transient or configuration), tool
  calls in the run's log.
- **VI, untrusted content**: the card's text is fenced, hidden characters are shown as codes, images are defused (027-FR-007).
- **VII, tests**: its own tests replay the runtime's recorded exchanges; CI job `paperclip-adapter`.
- **VIII, honest gaps**: the README's "What it does not do".

### Complexity Tracking

| Violation | Why needed | Simpler alternative rejected because |
|---|---|---|
| A program in TypeScript outside `services/` and `web/`, with no Dockerfile. "Architecture & Technology Constraints" allows another language for a *deployable program* (with a Dockerfile) and for browser code | It is neither: Paperclip loads it into its own server, so there is no image to build | A Python process behind Paperclip's `http` adapter: that adapter gives no run token, no cards and no result, and it would be a service to deploy. The other "Non-Python services" rules are kept: own directory and lock file, own tests and CI job, no import either way, a boundary test |

The constitution was not amended. If this reads as a deployable program, it needs an amendment first.

## Where the code is today

```text
app/adapters/inbound/api/events.py, schemas.py, routers/      # the event models, the card, the routes
app/adapters/outbound/redis/queue.py                          # queued with the job; the deadline
app/adapters/inbound/workers/agent_worker.py                  # started, superseded approvals
app/agent/graph/tool_node.py, app/domains/*/display.py        # tool events and their words
services/authlimit/                                           # registrations, platform tokens, blocks
integrations/paperclip/src/                                   # the adapter
tests/contract/                                               # recorded sequences, and the guide's adapter run as a test
```
