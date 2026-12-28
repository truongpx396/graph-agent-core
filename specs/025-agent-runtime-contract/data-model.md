# Data Model: A Runtime Contract an Agent Platform Can Drive

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from `openapi.json`, the code and the schema scripts. `openapi.json` is the source of truth for every shape below.

## 1. Stream events added by 4.0.0

| Event | Fields | Notes |
|---|---|---|
| `status` | `state` (`queued`, `started`; open), `at`, `worker` | `queued` is written in one transaction with the job |
| `usage` | `model`, `route`, `input_tokens`, `output_tokens`, `cached_input_tokens`, `cost_usd`, `model_calls` | an unknown value is null, never zero |
| `system_note` | `content` | had been sent and never declared |

Fields added to events that existed: `tool_start` (`call_id`, `label`, `tier`, `at`, `subject`), `tool_end` (`call_id`, `outcome`, `kind`, `duration_ms`, `summary`), `approval_required`
(`approval_id`, `items`), and `kind` in an error's `details` (`blocked`, `failed`, `lost`).

## 2. Approval request

| Field | Meaning |
|---|---|
| `approval_id` | a digest of the pending calls: the same pause always has the same id |
| `items[]` | per call: `call_id`, `tier`, `title`, `effect`, `target`, `visible_to`, `reversible` (always `false` today); `fields` came later |

States: waiting; answered once with its id; superseded (an answer with another id is refused with `approval_superseded` and runs nothing).

`chat_sessions.approval_waiting` (`postgres-init/27-chat-sessions-approval-waiting.sql`) marks a conversation that may be waiting. The checkpoint is the record; the mark may say "waiting" when nothing is, never
the reverse.

## 3. Runtime card (`GET /v1/runtime`)

`runtime`, `version`, `api`, `agents` (each domain: its name, its words, its tools with their tiers), `capabilities` (including what is not supported, such as steering), `auth`.

## 4. Request flags

`read_only`, `unattended`, `require_approval`: each can only make a turn stricter. (`autonomous`, the one exception, is specs/028.)

## 5. Platform registration (026)

A file the front door reads at start (`AUTHLIMIT_PLATFORMS_FILE`): `name`, `public_key_file`, `tenants`, `domains`, `approve` (default true), `per_minute`. Rules in
[contracts/platform-token.md](contracts/platform-token.md).

| Derived value | Form |
|---|---|
| Tenant and user the API sees | marked with the platform's name, separated by `~`, which no name may contain |
| Block | one platform user, refused until the operator removes it |

## 6. The adapter's own state (027)

None at rest. What it needs is on the task: the card, whose idempotency key is `gac:v1:<approval_id>:<run id>:<user>`, and its comments.

| Entity | Fields |
|---|---|
| Host settings (a file the operator writes, named by `GRAPH_AGENT_CORE_ADAPTER_CONFIG`) | `api_url`, `audience`, `platform`, `private_key_file`, `paperclip_api_url`, `allow_local_trusted`, `companies` (company to tenant and domains) |
| Agent settings | domain, `approvals` (`ask` or `unattended`), the status when answered, a time limit |
| Conversation id | a digest of company, agent, task, person and domain |
