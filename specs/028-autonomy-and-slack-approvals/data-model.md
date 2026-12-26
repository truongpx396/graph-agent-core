# Data Model: Autonomous Mode, Slack Notices and Approving from Slack

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from the code and the schema scripts.

## Part 1: autonomous mode (028)

### 1. Graph state (`app/agent/graph/state.py`, `autonomy.py`)

| Key | Meaning |
|---|---|
| `autonomous_message_id` | the question the mode was asked for; matches no later one |
| `auto_approved_calls` | the call ids decided when the model asked for them |
| `auto_approval_count` | how many this turn has used |
| `reached_outside` | an `outward` call was made; never goes back |

A checkpoint without them asks. No table and no version bump.

### 2. Who must agree

| Lock | Where |
|---|---|
| the domain | `AgentManifest.auto_approvable`; a tool of another tier stops the graph being built |
| the operator | `AUTO_APPROVE_TOOLS` |
| the person | `ChatRequest.autonomous`, for one message |

### 3. Settings and signals

`AUTO_APPROVE_TOOLS` (empty), `MAX_AUTO_APPROVALS_PER_TURN` (`3`). `agent_auto_approval_total{tool}`; alert `AutoApprovalBurst`.

## Part 2: connectors (029)

### 4. `notification_connectors` (`postgres-init/29-notification-connectors.sql`)

| Column | Notes |
|---|---|
| `tenant`, `id` | the primary key; every statement filters on both |
| `kind` | `slack` |
| `name`, `domains`, `enabled` | no domain named means every domain |
| `secret` | the webhook address; not encrypted; read back only to deliver or to test |
| `created_by`, `updated_by`, `created_at`, `updated_at` | |

Settings: `CONNECTORS_ADMINS` (empty: everyone signed in), `MAX_CONNECTORS_PER_TENANT` (`10`). Metric: `agent_team_channel_notify_total{sink="connector", outcome}`.

## Part 3: approving from Slack (030)

### 5. Redis keys

| Key | Holds | Lifetime |
|---|---|---|
| `approval:hints:<tenant>` | a bounded list of ids: who waits, in which conversation and domain | popped once; expires |
| `slack:approval:<token>` | what a message showed: Slack user, account, conversation, pause id, text, message | `SLACK_APPROVAL_TTL_SECONDS` |
| `slack:approval-claim:<token>` | that somebody decided | 600 s |
| `slack:approval-shown:<user>:<conversation>:<pause>` | that this pause is on screen | the same as the approval |
| `slack:link:state:<state>` | a sealed one-time state | `SLACK_LINK_STATE_TTL_SECONDS` |
| `slack:link:confirm:<token>` | a sealed question waiting for a yes | 300 s |
| `slack:link:user:<tenant>:<Slack user>` | a sealed refresh token | until `/agent logout` or a refused refresh |
| `slack:link:account:<tenant>:<account>` | the Slack users linked to an account | the same |

**States of an approval**: shown, claimed, resumed. A refused resume releases the claim. Expiry changes nothing but the answer to a click.

### 6. Settings

`SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_TEAM_ID`, `SLACK_TENANT`, `SLACK_PUBLIC_URL`, `SLACK_LINK_KEY` (needed to start), `SLACK_LINK_STATE_TTL_SECONDS` (`600`), `SLACK_APPROVAL_TTL_SECONDS` (`900`), and
the listener's port (`8082`).

### 7. Metrics

`channel_slack_request_total`, `channel_slack_approval_total`, `channel_slack_link_total`, `channel_slack_hint_total`, `agent_approval_hint_total`; alerts `SlackRequestsFailing`, `SlackRequestsUnsigned`.
