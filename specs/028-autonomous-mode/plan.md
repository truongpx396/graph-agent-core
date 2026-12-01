# Design: autonomous mode

**Spec**: [spec.md](spec.md). Built 2026-12-01 in one pull request.

## How a call is decided

```
agent ── model asks for calls ──▶ autonomy.plan(state, calls) ──▶ State.auto_approved_calls (checkpointed with the reply)
                                                                        │
      routing is unchanged: any write goes to human_approval ──▶ human_approval
                                                                  all calls in that list? ── yes ─▶ log, count, run
                                                                          └─ no ─▶ interrupt(), as before
```

The graph keeps its shape: no new node or edge, and no `STATE_SCHEMA_VERSION` bump. A checkpoint without the new keys asks.

**Why `agent` decides and the gate only reads.** `human_approval` runs again from its first line when a pause is resumed. A gate that worked out eligibility itself could, after a deploy or a changed setting, decide "approved" on a resume that carried "rejected", and run the call.

**Why the flag is a message id.** `autonomous_message_id` names the question it was asked for. A leftover value matches no later question, even from an entry point that never writes it.

## What changes

| Part | Change |
|---|---|
| Graph | `graph/autonomy.py` (the policy), four `State` keys, `agent` writes the plan, `human_approval` reads it |
| Domains | `AgentManifest.auto_approvable`; support and sales list one tool each |
| Settings | `AUTO_APPROVE_TOOLS` (empty), `MAX_AUTO_APPROVALS_PER_TURN` (3). The API (runtime card) and the workers (graph) must be given the same list |
| API | `ChatRequest.autonomous`, `RuntimeTool.auto_approve`, `tool_start.auto_approved` (4.7.0, all optional). The flag is part of the resubmission digest |
| Queue and workers | The job carries the flag; only the attended path passes it on |
| Web | A switch where the card lists something, the mode on the message, "without asking" on the step |
| Observability | `agent_auto_approval_total{tool}`, alert `AutoApprovalBurst` |

## Constitution Check

| Principle | How |
|---|---|
| I. Tenant isolation | Unchanged: the same tools with the same ctx checks and tenant-scoped SQL |
| II. Human approval | **Amended (3.0.0).** See Complexity Tracking |
| III. Typed tools | No new tool. `build_graph` refuses a listed tool that is not `mutating` |
| IV. Exactly-once | Unchanged: both tools run through `idempotent()` keyed by `tool_call_id` with a unique column; the decision is checkpointed, so a reclaim continues the same ids |
| V. Bounded, observable | Capped per turn; counted, logged, alerted; every unsure case asks |
| VI. Untrusted content | The risk this feature adds. An `outward` call ends the mode for the conversation; the rest is in the spec's accepted risks |
| VII. Tests | `tests/agent/graph/test_autonomy.py` runs real graphs and the real turn entry point with a scripted model; `tests/integration/test_autonomy_real_postgres.py` the same on the real checkpointer |
| Web client | The browser still sends no approval of its own; the new rule on a control that loosens a turn |

## Complexity Tracking

| Deviation | Why needed | Simpler alternative rejected |
|---|---|---|
| A non-`read_only` call runs with no person (Principle II as of 2.0.0 forbade it) | The request is to automate routine writes | **Keep 2.0.0 and automate nothing**: leaves the clicks. **A "bypass approvals" switch**: one setting would expose every outward tool to any planted instruction. **A classifier that judges each call**: not deterministic, and it reads the same hostile text |

## Rollout

Off by default. To turn it on, set `AUTO_APPROVE_TOOLS` for the API and the workers and restart both. To turn it off, empty it and restart; a pause already waiting is unaffected either way. Watch `agent_auto_approval_total` and the `auto_approved` log lines.

Not verified when written: no run against a real model, a real browser or a live stack.
