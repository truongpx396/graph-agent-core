# Implementation Plan: Autonomous Mode, Slack Notices and Approving from Slack

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Tasks**: [tasks.md](tasks.md)

## Part 1: autonomous mode (028)

Built 2026-12-01 in one pull request.

### How a call is decided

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

### What changes

| Part | Change |
|---|---|
| Graph | `graph/autonomy.py` (the policy), four `State` keys, `agent` writes the plan, `human_approval` reads it |
| Domains | `AgentManifest.auto_approvable`; support and sales list one tool each |
| Settings | `AUTO_APPROVE_TOOLS` (empty), `MAX_AUTO_APPROVALS_PER_TURN` (3). The API (runtime card) and the workers (graph) must be given the same list |
| API | `ChatRequest.autonomous`, `RuntimeTool.auto_approve`, `tool_start.auto_approved` (4.7.0, all optional). The flag is part of the resubmission digest |
| Queue and workers | The job carries the flag; only the attended path passes it on |
| Web | A switch where the card lists something, the mode on the message, "without asking" on the step |
| Observability | `agent_auto_approval_total{tool}`, alert `AutoApprovalBurst` |

### Constitution Check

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

### Complexity Tracking

| Deviation | Why needed | Simpler alternative rejected |
|---|---|---|
| A non-`read_only` call runs with no person (Principle II as of 2.0.0 forbade it) | The request is to automate routine writes | **Keep 2.0.0 and automate nothing**: leaves the clicks. **A "bypass approvals" switch**: one setting would expose every outward tool to any planted instruction. **A classifier that judges each call**: not deterministic, and it reads the same hostile text |

### Rollout

Off by default. To turn it on, set `AUTO_APPROVE_TOOLS` for the API and the workers and restart both. To turn it off, empty it and restart; a pause already waiting is unaffected either way. Watch `agent_auto_approval_total` and the `auto_approved` log lines.

Not verified when written: no run against a real model, a real browser or a live stack.

## Part 2: connectors (029)

*(The summary and the structure were written on 2026-12-27 from the merged code; the constitution check is the original text.)*

### Summary

A connector is a row a tenant owns. The team channel, which already posted an approved tool's text to one deployment-wide webhook, now also posts it to that tenant's rows. The tools did not change.

### Project Structure

```text
postgres-init/29-notification-connectors.sql
app/ports/outbound/connectors.py                    # ConnectorStore, ConnectorSink
app/adapters/outbound/postgres/connectors.py        # the rows
app/adapters/outbound/notify/{slack,team_channel}.py
app/agent/runtime/connectors.py                     # the rules: who, which address, how many
app/adapters/inbound/api/routers/                   # /v1/connectors
web/src/features/connectors/                        # the page
```

### Constitution check

- **I, tenant isolation:** the tenant is the ctx's, every statement filters on it and the id, the table carries its own `tenant`. A notice names its tenant from the tool's ctx, never from an argument.
- **II, approval:** no new tool and no tier change. The tools that post (`post_to_team_channel`, escalate, handoff) keep their tier and their approval; a connector is only a further place their already-approved text goes. A connector has no inbound route, so it cannot answer a pause. Nothing is made `auto_approvable`.
- **III, typed tools:** unchanged.
- **IV, exactly-once:** the post is a pivot send after a committed write, as the team channel always was: best-effort, never raising, never retried by the tool.
- **V, observable failure:** `agent_team_channel_notify_total{sink="connector",outcome}`, covered by `TeamChannelNotifyFailing`; every change is logged with tenant and person.
- **VI, untrusted content:** the text sent is what the tool already composed; the model cannot choose the destination (tenant, domain and URL are not tool arguments). The server-side request goes only to `hooks.slack.com` and follows no redirect.

### What part 3 needed from Slack

What it needed, and why it was not in this change (all four are in [specs/030](../028-autonomy-and-slack-approvals/spec.md)):
1. **A Slack user tied to a person.** Principle II: the answer is "the conversation's owner's". Telegram does this with account linking (ACCESS_PATTERNS 94); Slack needs the same (OAuth install, a Slack user id to principal link by the person's own sign-in).
2. **An inbound endpoint** for Slack's interactivity requests, with the request signature (`X-Slack-Signature`, timestamp window, signing secret) checked before anything is read. It would be a client of the chat API through the front door, like the Telegram bot (`tests/adapters/inbound/channels/test_channels_use_the_door.py`), not a route into the queue.
3. **The button's rules, as Telegram's** (CHANNEL_PATTERNS 92): a random token in the payload, one decision (first click claims it), expiry never acts, and a click by anyone but the owner does nothing.
4. **A bot token** (not an incoming webhook, which cannot receive a click) and per-tenant storage for it.

The page says plainly that a channel here carries notices only; an approval is answered in the chat, or in Slack with the linked bot of specs/030.

## Part 3: approving from Slack (030)

### What was built

- `app/adapters/inbound/channels/slack/`: `signature.py` (v0 HMAC over the raw body), `server.py` (the listener: `/slack/commands`, `/slack/interactivity`, the link callback and confirmation pages), `bot.py` (the flow), `approvals.py` (the record, the claim, the shown-marker), `link.py` (the link store and flow), `api.py` (the Slack Web API calls and block builders).
- `app/adapters/inbound/channels/approval_text.py`: how a pause is worded in plain text, moved out of Telegram so the two channels say it the same way.
- A port, `approval_hints` (`app/ports/outbound/approval_hints.py`), with a Redis adapter. The worker calls it after it publishes an `approval_required` event of an attended turn. The mechanics both ends share (the key, the bound, the expiry) are in `app/platform/approval_hints.py`; an inbound adapter may not import an outbound one.
- `Door` gained `waiting_approvals()` and `pending_approval(thread_id)`.
- The front door's routing: `/slack/commands` and `/slack/interactivity` (charged to the address under `webhook`) and the two link pages (under `signin`), since Slack cannot carry the door's token. `make slack-up`, a `slack-bot` service in dev and prod (profile `slack`), `make front-door-bootstrap ARGS="--slack-link-url <public>"` to register the link's return address.
- The Connectors page says plainly that a channel there carries notices and that approving is `/agent` in Slack, linked.

### Constitution check

- **I, tenant isolation:** the bot serves one tenant (`SLACK_TENANT`, else `DEFAULT_TENANT`) and refuses a link whose token names another. The hint list is per tenant (`approval:hints:{tenant}`). Every call to the API carries the linked person's own token, so the tenant is the token's, never a field of the Slack payload.
- **II, approval (non-negotiable):** *the only thing that approves is a click by the owner.* The button's token is random and carries no subject; the record names the Slack user it was shown for and the account it acts as; a click by another Slack user, a replayed click, an expired record and a duplicate never reach the API; the API repeats the owner check for the signed-in account, and `approval_id` makes a duplicate resume harmless (`approval_superseded`). Expiry never acts. A hint creates no approval and starts no turn: it only makes the bot look. The bot never cancels a pause. Nothing is made `auto_approvable`.
- **III, typed tools:** unchanged. No tool is added.
- **IV, exactly-once:** the decision is one `/chat/resume` call guarded by a `SET NX` claim and the pause's own `approval_id`; the side effect itself is still guarded by the tool's `idempotent()` as before. The hint is a notification, not a side effect.
- **V, observable failure:** `channel_slack_request_total{kind,outcome}`, `channel_slack_approval_total{outcome}`, `channel_slack_link_total{step,outcome}`, `channel_slack_hint_total{outcome}` and `agent_approval_hint_total{outcome}`; the background work is wrapped so a failure is a count and a log line with the ids, never a silent drop.
- **VI, untrusted content:** the text of a pause (a tool's arguments, which a model wrote) is escaped for Slack (`& < >`, CHANNEL_PATTERNS 138) and clipped, so a model cannot ping a channel or build a link inside an approval. The payload of a click is trusted only after its signature; its `user`, `team` and `value` are checked against the record, not acted on.
