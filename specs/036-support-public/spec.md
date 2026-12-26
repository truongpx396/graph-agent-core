# Feature Specification: `support-public`, an Assistant for a Deployment's Customers, and the Knowledge Each Domain May Read

**Feature Branch**: `feat/support-public-and-knowledge-domains` (#378, follow-up #379)

**Created**: 2026-12-10

**Status**: Built and merged. No live model run, real sign-in or browser check was made ([quickstart.md](quickstart.md), "Not verified")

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

## User Scenarios & Testing

*(Written on 2026-12-27 from the text of this spec and its tests; it had no stories.)*

### User Story 1 - A customer gets an answer from published pages only (Priority: P1)

1. **Given** a page tagged `support-public` and one with no tag, **When** a customer asks about both, **Then** the answer can use only the first.
2. **Given** a staff domain, **Then** it still reads the untagged pages.

### User Story 2 - A customer looks after their own tickets (Priority: P1)

1. **Given** a customer, **When** they ask to open a ticket, **Then** they approve it themselves and it is theirs.
2. **Given** another customer's ticket number, **Then** it reads as absent.
3. **Given** `PUBLIC_TICKETS_PER_DAY` tickets today, **Then** the next one is refused.

### User Story 3 - A customer cannot open a staff assistant (Priority: P1)

1. **Given** `STAFF_ROLES` is set and a person without such a role, **When** they name a staff domain, **Then** it is answered like a domain that does not exist.
2. **Given** a public domain, **Then** any signed-in person of the tenant may open it.

### Edge Cases

- A scope that would match nothing is refused, because an empty filter would match every document.
- A public domain with an `outward` or automatic tool, or without its own bound search, does not build.
- `STAFF_ROLES` empty means no check: a deployment with customers must set it first.

## Requirements

*(Numbered on 2026-12-27.)*

### Functional Requirements

- **FR-001** A document MAY carry the domains that may read it; a public domain MUST NOT read an untagged one.
- **FR-002** The scope MUST come from the domain's manifest, for the search tool, the pre-fetch and a specialist alike, and one that disagrees MUST NOT build.
- **FR-003** A public domain MUST have no `outward` and no automatically approved tool.
- **FR-004** A staff domain MUST be opened only with a role in `STAFF_ROLES` when that is set, and a refusal MUST look like an unknown domain.
- **FR-005** `open_ticket` MUST derive the requester in code, run exactly once and notify nobody.
- **FR-006** A customer MUST see only their own tickets.
- **FR-007** Tickets for each person and day MUST be capped, and refused domains counted.
- **FR-008** With no new setting and no tag, every existing domain MUST read what it read before.

### Key Entities

- **Audience**: `staff` or `public`, a property of a domain.
- **Knowledge scope**: the domains whose documents a domain reads, and whether it reads untagged ones.

## Success Criteria

*(Written on 2026-12-27.)*

- **SC-001** On a real Qdrant, a public domain's search never returns an untagged document or one tagged for another domain.
- **SC-002** Every registered domain's bound search agrees with its manifest.
- **SC-003** No route tells a person without the role that a staff domain exists.

## Assumptions

- Customers are people of the operator's tenant with an account.
- An editor who may upload may also decide what customers read; there is no separate publisher.

## Not built

- A separate **publisher role**: an editor (pattern 169) can tag any page for customers.
- **Editing a tag** without uploading again, or listing documents by tag; the web client's upload form does not offer `domains`.
- A **customer-only web shell**: the client lists `support-public` like any agent.
- Gating **every** tenant-level route: `/usage` and `/v1/connectors` are staff-only; the rest were reviewed and left (pattern 172, Gaps).
- A **per-customer** cost cap beyond the tenant's and person's existing budgets and the front door's rate limits.
