# Specs

What each feature was meant to do, how it was planned and what proves it, one folder for each feature or group of closely related ones. The index below finds a number; the rest of the repository cites them as `specs/016`.

`/speckit-specify` numbers a new feature one above the highest `NNN-*` folder here, so the next is **040**.

## Index

| Number | What it is | Folder |
|---|---|---|
| 001 | The RAG agent's turn | [001-core-rag-agent-turn](001-core-rag-agent-turn/spec.md) |
| 002 | Tenant isolation and memory | [002-tenant-isolation-and-memory](002-tenant-isolation-and-memory/spec.md) |
| 003 | Approval and exactly-once writes | [003-approval-and-exactly-once-writes](003-approval-and-exactly-once-writes/spec.md) |
| 004 | Serving, the queue and the front doors | [004-scalable-serving-and-front-doors](004-scalable-serving-and-front-doors/spec.md) |
| 005 | Several domains on one graph | [005-multi-domain-composition](005-multi-domain-composition/spec.md) |
| 006 | Document ingestion | [006-document-ingestion](006-document-ingestion/spec.md) |
| 007 | Skills and subagents | [007-skills-and-subagents](007-skills-and-subagents/spec.md) |
| 008 | Observability and cost governance | [008-observability-and-cost-governance](008-observability-and-cost-governance/spec.md) |
| 009 | MCP, web crawl and sandbox | [009-mcp-crawl-and-sandbox](009-mcp-crawl-and-sandbox/spec.md) |
| 010 | Credit billing readiness | [the billing package's](010-credit-billing-readiness/README.md) |
| 011 | The billing module's boundary | [the billing package's](011-billing-module-boundary/README.md) |
| 012 | Billing migrations, run again safely | [the billing package's](012-billing-migrate-idempotency/README.md) |
| 013 | Billing owns the meter | [the billing package's](013-billing-owns-the-meter/README.md) |
| 014 | Model serving and the evaluation harness | [014-model-serving-eval-harness](014-model-serving-eval-harness/spec.md) |
| 015 | Label sets and tiered model routing | [015-label-sets-and-tiered-routing](015-label-sets-and-tiered-routing/spec.md) |
| 016 | The decision interface (`POST /v1/decide`) | in [015-label-sets-and-tiered-routing](015-label-sets-and-tiered-routing/spec.md) |
| 017 | The MCP gateway | [017-mcp-gateway](017-mcp-gateway/spec.md) |
| 018 | Edge authentication and rate limits (authlimit) | [018-authlimit-edge-auth](018-authlimit-edge-auth/spec.md) |
| 019 | Ports and adapters | [019-hexagonal-architecture](019-hexagonal-architecture/spec.md) |
| 020 | The CLI and Telegram through the front door | [020-channels-behind-front-door](020-channels-behind-front-door/spec.md) |
| 021 | Telegram: approvals by button, webhook, linking | in [020-channels-behind-front-door](020-channels-behind-front-door/spec.md) |
| 022 | PgBouncer and Pyroscope | [022-pooling-profiling-and-tracing](022-pooling-profiling-and-tracing/spec.md) |
| 023 | The web client in React | [023-web-client](023-web-client/spec.md) |
| 024 | Distributed tracing | in [022-pooling-profiling-and-tracing](022-pooling-profiling-and-tracing/spec.md) |
| 025 | The runtime contract an agent platform can drive | [025-agent-runtime-contract](025-agent-runtime-contract/spec.md) |
| 026 | Trusted platforms | in [025-agent-runtime-contract](025-agent-runtime-contract/spec.md) |
| 027 | The Paperclip adapter | in [025-agent-runtime-contract](025-agent-runtime-contract/spec.md) |
| 028 | Autonomous mode | [028-autonomy-and-slack-approvals](028-autonomy-and-slack-approvals/spec.md) |
| 029 | Connectors: a tenant's own Slack channels | in [028-autonomy-and-slack-approvals](028-autonomy-and-slack-approvals/spec.md) |
| 030 | Approving from Slack | in [028-autonomy-and-slack-approvals](028-autonomy-and-slack-approvals/spec.md) |
| 031 | Shared team conversations, readers and approvers | [031-team-conversations](031-team-conversations/spec.md) |
| 032 | System runs | in [031-team-conversations](031-team-conversations/spec.md) |
| 033 | The team mailbox | [033-team-mailbox](033-team-mailbox/spec.md) |
| 034 | Mail scenarios, the demo and the team's notices | in [033-team-mailbox](033-team-mailbox/spec.md); its "Part N" are in the [plan](033-team-mailbox/plan.md) |
| 035 | Turn hints | in [031-team-conversations](031-team-conversations/spec.md) |
| 036 | `support-public`, and who may read which documents | [036-support-public](036-support-public/spec.md) |
| 037 | The playbook board and the verdict gate | in [033-team-mailbox](033-team-mailbox/spec.md) |
| 038 | Connected apps | [the connections package's](038-connected-apps/README.md) |
| 039 | Knowledge pages: documents read into reviewed facts and cited pages | [039-knowledge-pages](039-knowledge-pages/spec.md) |

The finance domain was built in a copy of this repository and has no spec here; its design is [docs/FINANCE_CONTROL.md](../docs/FINANCE_CONTROL.md).

## What a folder holds

| File | Answers |
|---|---|
| `spec.md` | what, for whom and why: stories, requirements, success criteria, what is left out |
| `plan.md` | how: the structure, the constitution check, what was accepted and why |
| `research.md` | the decisions, with what was rejected |
| `data-model.md` | the state, the tables, the keys, the settings |
| `contracts/` | what others rely on, and the invariants a change must preserve with the test that holds each |
| `quickstart.md` | how to prove it works, and what was never verified |
| `tasks.md` | the work; an open box in a merged feature is a known gap |
| `checklists/requirements.md` | the quality of the spec itself |

`tests/core/test_specs_layout.py` holds this: every folder has all eight, every number the repository cites is in the index, and every link in a spec resolves. A folder that is only a pointer to a package holds one
`README.md` and is exempt.

A small feature that continues a merged one goes in that one's folder when they share a contract and a reader would need both. It still takes its own number and gets a row in the index.

## Grouped specs

On 2026-12-27 the eleven folders from 015 to 036 except 018 were completed, and eleven small specs moved into the feature they continue. In a grouped folder:

- an id with no number is the folder's own (`FR-001` in `015-…` is spec 015's);
- the id of a spec that moved in carries its number: `016-FR-001`, `021-T010`, "User Story 026-1", `027-R1`. A document that says "specs/016, FR-001" means `016-FR-001`;
- text written on that day says so. The rest is the original text, moved.

A file that says **Retrospective** was written after the feature was merged, from the code, the tests and the pull requests. Where no record of a rejected alternative was found, it says that too.

## Reading an older spec: paths have moved

A spec records the paths of the day it was written. The code was reorganised several times afterwards (specs/019 above all).

For any `app/agent/<name>.py` in 001-009:

| Was | Is |
|---|---|
| `graph.py` | `graph/core.py` |
| `graph_<x>.py` | `graph/<x>.py` (`graph_skills` is `graph/skill_guards.py`, `graph_tools` is `graph/tool_guards.py`) |
| `runtime.py`, `runtime_stream.py` | `runtime/core.py`, `runtime/stream.py` (`runtime_legacy_stream.py` was removed) |
| `sessions.py` | `runtime/sessions.py` |
| `tools.py` | `tools/builtin.py` |
| `skills.py`, `subagents.py` | `tools/skill_catalog.py`, `tools/subagent_catalog.py` |
| `subagent_tools.py`, `subagent_domain_tools.py` | `tools/run_subagent.py`, `tools/run_subagent_domain.py` |
| `budgets.py`, `budget_holds.py`, `budget_policies.py`, `spend.py`, `pricing.py`, `metering.py`, `usage_events*.py`, `usage_reconcile.py` | the same names under `cost/` |
| `gateway.py`, `moderation.py`, `tool_idempotency.py` | the same names in `app/core/` |
| `sql_store.py` | `app/platform/sql_store.py` |
| `model_resolver.py` | `app/adapters/outbound/litellm/model_catalog.py` |
| `manifest.py` (`AgentManifest`, `DomainPlugin`) | `app/ports/outbound/domains.py` |
| `memory.py` | `app/adapters/outbound/qdrant/memory.py` |
| `_arun_with_timeout`, `_run_with_timeout`, `_ctx_or_refuse`, `_ctx_from_config`, `_NO_CTX_REFUSAL`, `TOOL_TIMEOUT_SECONDS` (in `tools.py`) | `arun_with_timeout`, `run_with_timeout`, `ctx_or_refuse`, `ctx_from_config`, `NO_CTX_REFUSAL`, `TOOL_TIMEOUT_SECONDS` in `app/core/tool_runtime.py` |

Elsewhere, in any spec:

| Was | Is |
|---|---|
| `app/api/` | `app/adapters/inbound/api/` |
| `app/channels/` | `app/adapters/inbound/channels/` (`chat.py`, `cli_auth.py` are `cli/chat.py`, `cli/auth.py`; `telegram*.py` are in `telegram/`) |
| `app/mcp/` | `app/adapters/inbound/mcp/` for the servers and the gateway, `app/adapters/outbound/mcp/` for the client |
| `app/job_queue/` | the consumers in `app/adapters/inbound/workers/`, the producers in `app/adapters/outbound/redis/` |
| `app/retrieval/` | `app/adapters/outbound/{qdrant,embeddings,redis}/` |
| `app/core/{telemetry,profiling,logging_config,internal_identity}.py` | the same names in `app/platform/` |
| `app/core/serper.py`, `app/domains/notify.py`, `app/domains/sandbox_tools.py`, `app/core/classification.py` | under `app/adapters/outbound/`: `web/serper.py`, `notify/team_channel.py`, `mcp/sandbox_tools.py`, `mlservice/classification.py` |
| `docker/ml-service/` | `services/ml-service/` |
| `deploy/compose/`, `deploy/caddy/`, `deploy/env/` | `deploy/{dev,prod}/` and `deploy/shared/` |
| `scripts/<name>.py` | `scripts/{jobs,checks,tools}/<name>.py` |

Tests moved with their module: `tests/agent/test_<x>.py` is under `tests/agent/{cost,graph,runtime,tools}/`, and `tests/{api,channels,mcp,job_queue,retrieval}/` under `tests/adapters/`. `git log --follow` finds the rest.
