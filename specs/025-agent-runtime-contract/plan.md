# Implementation Plan: a runtime contract an agent platform can drive

**Spec**: [spec.md](spec.md) · **Source**: [AGENT_PLATFORM_ALIGNMENT_PLAN.md](../../docs/AGENT_PLATFORM_ALIGNMENT_PLAN.md), which has the shapes of each event and the phase table. This file records only what changed or was decided since.

## Decisions (2026-11-28)

| Question | Decision | Why |
|---|---|---|
| The plan says every change is additive and a minor version | **One major version, 4.0.0**, declaring `status`, `usage`, `system_note` and `approval_superseded` at once | Measured with oasdiff 1.35.0: a new member of the event union is `response-property-one-of-added` and a new error code is `response-property-enum-value-added`, both errors that need a major version. Optional fields pass. Loosening the gate would have hidden the same change in every other document |
| `usage` and `approval_superseded` are declared before they are sent | Accepted | The alternative is a second and third major version |
| Open vocabularies | `status.state` and `usage.route` are strings with `x-extensible-enum`, not enums | A value added to a response enum is another major version |
| Spec number | 025 | 024 was taken by distributed tracing after the plan was written |
| Delivery | One PR at a time, reviewed and merged before the next | |

## Step 1: the contract and the `status` event

- **Models** (`api/events.py`): `StatusEvent`, `UsageEvent`, `SystemNoteEvent`. `system_note` has been sent since pattern 16 and was never in the document.
- **Producer** (`outbound/redis/queue.py`): a turn or resume writes the job, its owner and `queued` in one `MULTI`. A worker cannot read the job before the transaction applies, so `queued` is always first, and a refused write leaves neither.
- **Worker** (`inbound/workers/agent_worker.py`): `started` is published after the stale cancel flag is cleared, never before: a client may press stop as soon as it is told, and a later clear would erase that.
- **Worker label**: `w-<random>`, the suffix of the consumer name without the host name, which a caller must not learn (pattern 30).
- **Deadline** (`queue.py::read_results_from`): ends at the first event that is not `queued`. A reader resuming from a position asks the stream whether a worker ever wrote to it: before this change no position existed until a worker had written one.
- **Channels**: all three ignore a type they do not know. The door now says the connection was lost, not that nothing was sent, once the API has answered with an event.

## The rest of phase 1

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

## Phase 2, the web UI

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

## Phase 3, discovery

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

## Phase 4, integration

One pull request. Pattern 124. The run API (A9) is not built: nothing needs it yet.

| Decision | Why |
|---|---|
| Recordings come from the real routes, queue, worker and graph, over an in-memory Redis, with a scripted model | Hand-written event lists would record what we believe is sent |
| Volatile values are replaced with fixed ones of the same shape | A recording stays valid against the document, so an adapter can replay it |
| The guide's adapter is executed by a test | The source plan's sketch ignored `retry`, which would have shown rejected text |
| The platform "as itself" is an ordinary user, not a client-credentials token | The `api-<tenant>` clients have no such grant, and what its token would carry is unchecked (differs from the source plan's C3) |
| `retry` before a reclaimed turn's continuation | The recordings showed the answer appended to itself |

Constitution check: no tool or tier changes; nothing approves (II). The guide states that the runtime cannot tell a person's approval from a platform's holding that person's token. Recordings hold invented data only.

## Later steps

As the source plan's section 8, with these differences: every PR after step 1 is a minor version (phase 1 ends at 4.1.0, and phase 2 changes no contract); the web phases target `web/` (a `web/DESIGN.md` and a vitest guard replace the `static/` ones, and the ES-module split no longer applies).

## Constitution Check

- **I, tenant isolation**: step 1 adds no read path; the stream's owner check is unchanged. The runtime card and `/chat/approvals` (later) are scoped to the caller.
- **II, mandatory approval**: nothing approves. Later flags (`read_only`) only restrict; `approval_id` narrows what an approval applies to.
- **III, fixed tools**: no tool changes in step 1. Tool display metadata (later) is code beside each tool, never model output.
- **IV, exactly-once**: no write tool is added. `queued` is part of the publish transaction, so a failed publish leaves nothing to dedupe. `approval_id` (later) makes a resume single-use for one pause.
- **V, bounded and observable**: the first-response deadline now also covers a reader that saw only `queued`. A failed `started` write fails the job before anything runs, as any publish failure does.
- **VI, untrusted content**: status carries no outside text. Later labels and summaries are capped and scrubbed.
- **VII, tests**: hermetic tests for the order, the deadline and the stop race; the real-Redis tier for the transaction.
- **VIII, docs**: RUNTIME_PATTERNS.md 117, the turn and approval diagrams, README.
