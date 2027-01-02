# Documentation

The repository's [README](../README.md) is the front page: what this project is, how to run it and what is built. The finance domain has its own documents: [FINANCE_OVERVIEW.md](FINANCE_OVERVIEW.md) (what it does in plain words), [FINANCE_CONTROL.md](FINANCE_CONTROL.md) (the design note: what it checks before, at and after a payment, what is built, what is not), [FINANCE_DATA.md](FINANCE_DATA.md) and the demo ([DEMO.md](DEMO.md), [DEMO_REFERENCE.md](DEMO_REFERENCE.md)); [ORIGIN.md](ORIGIN.md) says how it was built in a copy of this repository and merged back. This folder holds the design and reference documents behind the runtime.

## Start here

| Read | When you want to know |
|---|---|
| [ARCHITECTURE_DIAGRAMS.md](ARCHITECTURE_DIAGRAMS.md) | The whole system as Mermaid maps: processes, layers, the graph, and a sequence diagram for each critical flow. The best first read |
| [ARCHITECTURE.md](ARCHITECTURE.md) | The layering rules: rings, ports and adapters, what may import what, how to add a port, and the tests that enforce it |
| [GRAPH_PATTERNS.md](GRAPH_PATTERNS.md) | Why the agent graph is built the way it is, its flow, and what is and is not built |
| [INTEGRATION.md](INTEGRATION.md) | How another system drives this runtime: identity, the event stream, approvals, retries, a tested adapter |

## Patterns, by concern

Each pattern states the mechanism, the real bug behind it and the gap still open. They share one number sequence ([below](#pattern-numbers)).

| Read | Patterns | About |
|---|---|---|
| [GRAPH_PATTERNS.md](GRAPH_PATTERNS.md) | 1-10, 12-17, 19, 22, 23, 25, 27, 34-36, 39, 41, 44-47, 70, 71, 79-81, 104, 105, 109, 111, 114, 115, 118, 119, 122, 130, 133, 134, 174, 175, 180 | The graph: loop, approval, cancellation, context and cache nodes, checkpointing, composition, a playbook's rule as a gate in code, an answer that claims a write that never ran |
| [RUNTIME_PATTERNS.md](RUNTIME_PATTERNS.md) | 11, 29-31, 37, 43, 49, 96, 99, 112, 113, 116, 117, 121, 123, 124, 127, 129, 147, 153, 154, 158, 163, 165 | The queue, the workers, pools, metrics, logs, tracing, trace scores, ratings, the error envelope, the web UI and its container, the mailbox watcher's pass, the Monday review's start, whether the team answered, automatic mail and strangers in a thread, a run that stops, watching a turn someone else started |
| [ACCESS_PATTERNS.md](ACCESS_PATTERNS.md) | 82, 84-86, 97, 98, 103, 126, 140-145, 150, 155, 169-172, 194, 205, 207, 208 | The front door, signed identity, revocation, the MCP gateway, production routing, registered platforms, shared conversations and their roles, system runs a pipeline starts, which domains a deployment shows, a pause only an account's owner may answer, disconnecting an account, a team's account |
| [CHANNEL_PATTERNS.md](CHANNEL_PATTERNS.md) | 42, 89, 91-94, 131, 137-139, 161, 162, 166, 167, 173, 176, 178, 179, 221 | The CLI, Telegram, Slack approvals, the Paperclip adapter, the Connectors page (Slack notices), how a notice names a person, the team's notices and the pages that show them, a playbook's steps, an answer's kept trail, a paused run's steps and its start card's mail, what the playbook board claims and shows, the lists that name a run by its mail, the board's count, a run card's trace, the web client's navigation, search and phone layout |
| [TOOL_PATTERNS.md](TOOL_PATTERNS.md) | 21, 28, 32, 50, 78, 87, 108, 110, 148, 151, 152, 157, 181, 186-193, 195-203, 206, 209-217, 219, 220 | Data tools, MCP in and out, scrubbing, crawl and sandbox, web search, reading a stored mail, what a mail's reader sees, a finance write that records what the rules support, a ledger import that never deletes, a hold the payment run reads and a choice moved from the model to code, an invoice number that is all of it and a shortfall code never settles, one payment for several invoices, a payment batch screened against the books, a bank's statement file read and made to foot, the one-year test, the finance domain kept to what the payment control needs, the finance jobs as one container, and the tools that act in a person's own Gmail and Google Calendar, in their files, in their Notion, in their Slack and through their Telegram bot, what their first run against the real Google and the real Notion found, an approval that could run nothing, and Google's MCP servers used as a transport |
| [RETRIEVAL_AND_MODEL_PATTERNS.md](RETRIEVAL_AND_MODEL_PATTERNS.md) | 18, 20, 24, 33, 38, 67, 68, 73, 74, 128, 132, 136, 149, 156, 164, 224, 225, 226, 228 | Memory, retrieval, ingestion, embeddings, model choice and routing, the mail classifier, screening a long text, a system run's opening and a playbook found by name, knowledge pages |
| [COST_GOVERNANCE.md](COST_GOVERNANCE.md) | 26, 51, 57, 58, 62-64, 74, 120, 135 | How spend is priced, metered and capped; the gateway backstop |
| [ENGINEERING_PATTERNS.md](ENGINEERING_PATTERNS.md) | 40, 48, 59, 60, 69, 72, 75-77, 83, 86-88, 90, 95, 100-102, 106, 107, 125, 146, 159, 160, 177, 182-185, 204 | Settings, tests, builds and measurements, test emails as data, the mail demo, a scenario's expected tool calls, a copy's own image names, a container's working set, a suite that ignores `.env`, a restart policy and what the service needs |
| [`packages/billing/docs/PATTERNS.md`](../packages/billing/docs/PATTERNS.md) | 52-56, 61, 65, 66 | The credit wallet, webhooks, export, reconciliation |

## Reference and records

| Read | What it is |
|---|---|
| [WORKER_CONCURRENCY.md](WORKER_CONCURRENCY.md) | How the queue workers scale and how to size them |
| [BILLING_INTEGRATION.md](BILLING_INTEGRATION.md) | The app's side of the billing seam (the package's own docs are in `packages/billing/docs/`) |
| [PRODUCTION_REVIEW.md](PRODUCTION_REVIEW.md) | The 2026-11-13 review as work orders (R01 to R35). Most are done; R12, R19 and R34 are open. It holds the evidence the pattern files leave out |
| [AGENT_PLATFORM_ALIGNMENT_PLAN.md](AGENT_PLATFORM_ALIGNMENT_PLAN.md) | The plan to make the runtime and web UI drivable by an agent platform, built one pull request at a time ([specs/025](../specs/025-agent-runtime-contract/tasks.md)) |
| [KNOWLEDGE_PAGES_RESEARCH.md](KNOWLEDGE_PAGES_RESEARCH.md) | Research and a proposal for knowledge pages: facts with their source and dates, reviewed by a person. What Javis OS does, today's search score, where to store it, and the plan, now built in #426 and #427 |
| [AGENT_GRAPH_FIXES.md](AGENT_GRAPH_FIXES.md) | A record of the 2026-10-15 graph review. Finished; it can be deleted |

## Pattern numbers

Code and tests cite a pattern by number ("pattern 43"), so a number is **never reused, moved or renumbered**. A pattern that leaves a document leaves a row in [GRAPH_PATTERNS.md](GRAPH_PATTERNS.md#where-the-other-numbers-live), so a comment saying "GRAPH_PATTERNS.md pattern 43" still finds its way to [RUNTIME_PATTERNS.md](RUNTIME_PATTERNS.md); the table above is the full map.

- A bare number means the document you are reading. Cite another document's pattern with its file: `COST_GOVERNANCE.md 74`, `ENGINEERING_PATTERNS.md 86`.
- Three numbers were each used twice before this rule existed and cannot be changed now: **74** (strict tool schemas, and the gateway's view of spend), **86** (the API's identity, and smoke checks) and **87** (web search, and live tests).
- The next free number is **230** (227 to 229 belong to #430 and the two after it; 222 and 223 belong to #424 and #425).

## Elsewhere

- [`.specify/memory/constitution.md`](../.specify/memory/constitution.md): the non-negotiable rules.
- [`specs/`](../specs/): one folder per feature (Spec Kit).
- [`deploy/README.md`](../deploy/README.md): the production runbook. [`evals/README.md`](../evals/README.md): model evaluation.
- [`CLAUDE.md`](../CLAUDE.md): the map of the code for agents and newcomers.

## Writing a document here

Say what the code does and why, not how the change was reached. Keep a pattern to the mechanism, the failure that motivated it (one line) and the gap still open; put long evidence in a work order or a spec and link to it. A file or function a document names must exist: `tests/core/test_doc_references.py` checks the main documents. A Mermaid diagram must render: `;` inside a sequence-diagram message ends the statement and breaks the whole diagram.
