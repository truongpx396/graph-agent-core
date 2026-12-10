# Feature Specification: `support-public`, an assistant for a deployment's customers, and the knowledge each domain may read

**Branch**: `feat/support-public-and-knowledge-domains` | **Date**: 2026-12-10 | **Status**: built in one change; see "Not verified"

**Constitution**: 5.1.0 (Principle I, a `domains` tag narrows retrieval; Principle II, "Customer-facing domains").

## Why

Every domain so far served the deployment's own staff, and "Tier-1 Support Copilot" was named like something for customers. On 2026-12-09 a review of what a *hybrid* agent (customers and staff) would need found four things the design could not say:

1. **A ticket number reached any requester's ticket** (fixed in #373, pattern 170).
2. **Anyone who could sign in could change the knowledge base** (fixed in #374, pattern 169).
3. **The knowledge base was tenant-wide.** Ecorp, support and sales read the same pages, so a page a customer's agent may quote could not be told apart from a runbook.
4. **A domain was a choice of agent, not a boundary.** Any signed-in person of a tenant could name any domain in `X-Domain`; a customer could open Ecorp and read its employee directory.

And one rule that did not exist: **a customer's approval is not a staff member's.** Mandatory approval asks the conversation's owner. For a customer that is right for what stays in their own scope (a ticket of their own, a comment on it: a form they submit) and wrong for anything that costs the operator or reaches outside.

## What it is

Four parts that depend on each other, built together because none is safe alone (a customer-facing domain with a tenant-wide knowledge base leaks; a tagged knowledge base with no audience rule has nothing to hold the tag against):

| Part | What | Pattern |
|---|---|---|
| **Knowledge by domain** | A document point may carry `domains: [..]`. A domain reads the documents that list it, and a staff domain also the untagged ones; a customer-facing domain never does. | ACCESS 171 |
| **Audience** | `AgentManifest.audience` is `staff` or `public`. A public domain has no `outward` tool, no `auto_approvable` tool and its own bound `search_docs`, or the graph does not build. | ACCESS 172 |
| **Domain access** | A staff domain is opened by a person holding a `STAFF_ROLES` role; a public one by anyone signed in. A refused domain reads as an unknown one. | ACCESS 172 |
| **`support-public`** | The first public domain: the published pages, the caller's own tickets, `open_ticket`. | ACCESS 172 |

## Decisions, and what was rejected

| Question | Chosen | Rejected, and why |
|---|---|---|
| Where the tag lives | `domains: list[str]` on each document point, a keyword index, one collection | A collection per domain: re-embedding and identity records per collection (pattern 67), a second search for the staff who read both, and no way for one page to be for two domains |
| What an untagged document means | The team's: staff domains read it, a public one never does | Everyone's: a page nobody tagged would reach customers. Also the only choice that needs no backfill, so nothing changes for a deployment until it tags something |
| How a domain's scope is bound | One value from the manifest (`knowledge_scope()`), given to the tool (`make_search_docs`), to the pre-fetch (`build_graph`) and to a specialist (`run_subagent_impl`) | A request-time header or `config` key: a stamp somebody forgets is a silent fail-open. A bound tool that disagrees with its manifest is refused at build, and a registry-wide test holds every domain to it |
| A domain a person may not open | Answered as one that does not exist (422, listing only what they may open) | 403: it confirms the team's assistants exist and names them |
| Who is staff | `STAFF_ROLES` on the verified token. Empty means no check | Default-deny: it would lock every existing deployment out of every domain on upgrade. The cost, a deployment with customers and no `STAFF_ROLES` treats them as staff, is written in the pattern, the env files and the constitution ("MUST name it first") |
| Who may approve a customer's write | The customer, for own-scope writes (`open_ticket`, `add_ticket_comment`) | Staff only: a customer could then do nothing in their own interest, and the approval card would have to travel to someone who cannot judge a customer's own words |
| Escalating | `open_ticket` writes a row of the customer's own and notifies nobody | `create_ticket(escalation_reason=...)`: posts to the operator's channel on a customer's say-so, which is an operator-cost action a customer must not approve |
| Where the customer-facing prompt and skills live | `app/domains/support-public/` (data only: `prompt.md`, `skills/`), the code in the `support` module (`public.py`, `public_tools.py`) | A fifth module: it would import the support module's tools, and a module imports no other (`tests/core/test_architecture_layers.py`) |

## The rules (Constitution check)

- **I (tenant isolation).** The tag only narrows `Policy.lower`'s scope, inside the Qdrant pre-filter. A scope that would match nothing is refused where it is made, and again where the filter is built, because an empty `should` matches every point. Proved against a real Qdrant (the empty list and the missing key both count as untagged; a memory is untouched).
- **II (approval).** `check_audience` at build time: no `outward`, no `auto_approvable`, own bound search. The customer approves own-scope writes only; autonomous mode never applies. A staff domain is unchanged.
- **III (typed tools).** `open_ticket` has an explicit `args_schema` with bounded fields and no priority or escalation the model could set; the target (the requester) is derived by code.
- **IV (exactly once).** `open_ticket` goes through `idempotent()` and reaches the store with the provider's `tool_call_id` (row-level `UNIQUE`, as `create_ticket`). The per-day cap is a courtesy to the queue, not a boundary: it reads the newest rows, so a race can let one extra through.
- **V (bounded).** `PUBLIC_TICKETS_PER_DAY`; refused domains are counted (`agent_domain_access_total`).
- **VI (untrusted content).** Every tool result the customer-facing agent reads is framed as before; its prompt says a pasted page or a search result is data. Behaviour cases for planted instructions are in `scripts/checks/prompt_behaviour.yaml`.
- **VII (tests).** Real-backend test for the filter. The ticket SQL is unchanged and already has a real-Postgres test (pattern 170).

## Not built

- A separate **publisher role**: an editor (pattern 169) can tag any page for customers.
- **Editing a tag** without uploading again, or listing documents by tag; the web client's upload form does not offer `domains`.
- A **customer-only web shell**: the client lists `support-public` like any agent.
- Gating **every** tenant-level route: `/usage` and `/v1/connectors` are staff-only; the rest were reviewed and left (pattern 172, Gaps).
- A **per-customer** cost cap beyond the tenant's and person's existing budgets and the front door's rate limits.

## Not verified

- **No live model run.** The prompt, the skill and the 15 behaviour cases for `support-public` were written, not judged: `make prompt-check` (about 5 minutes, a hosted model's quota) has not been run on them, and no DeepEval suite exists for the domain. Treat its wording as a first draft.
- **Nothing was run through a real front door or a real sign-in.** The role checks are tested with the identity installed through the dependency, as the editor-role tests are; no Casdoor token carrying `staff` or `customer` was minted. A customer's first sign-in is the first thing to try.
- **A real Postgres run of `open_ticket`.** It uses the store method `create_ticket` already uses; its SQL was not run again.
- **The web client in a browser.** Types were regenerated and `suggestions.json` has entries for the new domain; the page was not opened.
- **A deployment that serves it.** `AGENT_WORKER_DOMAINS` must name `support-public` (dev's `all` does); no worker was started with it.

## Rollout

Nothing changes until an operator acts. To serve customers: (1) set `STAFF_ROLES` and give the role to the team, **before** a customer can sign in; (2) add `support-public` to `AGENT_WORKER_DOMAINS`; (3) upload the pages customers may see with `domains=support-public`; (4) `make qdrant-indexes COLLECTION_NAME=docs` once, for a collection made before this (filters work without it, more slowly).

## Size

This is one change by the requester's choice and exceeds the 1,000-line ceiling of CLAUDE.md. The commits read in three themes: (1) the constitution, spec and patterns; (2) the tag, the scoped retrieval, the audience rule and domain access, with the contract, deploy and web files they change; (3) `support-public`. They are an order to read in, not three changes that each pass: the docs name files that arrive later, and the tests of (2) use the `support-public` domain from (3), so measured on their own the first fails one test and the second fourteen. A real split would first move those tests to a customer-facing fixture domain.
