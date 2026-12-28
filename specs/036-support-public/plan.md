# Implementation Plan: `support-public` and the Knowledge Each Domain May Read

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Tasks**: [tasks.md](tasks.md)

**Status**: assembled 2026-12-27; the constitution check, the rollout and the size are the original text.

## Summary

A domain declares its audience and the knowledge it reads. Code holds both when the graph is built, and the front of the API holds who may open the domain. `support-public` is the first domain that uses them.

## Project Structure

```text
app/core/{domain_access,knowledge_scope}.py     # who may open a domain; which documents it reads (pure)
app/agent/graph/audience.py                     # check_audience, when the graph is built
app/domains/support/{public,public_tools}.py    # the manifest and the tools
app/domains/support-public/                     # the prompt and the skills, no code
app/ports/outbound/domains.py                   # AgentManifest.audience, knowledge_domains
```

## Constitution Check

- **I (tenant isolation).** The tag only narrows `Policy.lower`'s scope, inside the Qdrant pre-filter. A scope that would match nothing is refused where it is made, and again where the filter is built, because an empty `should` matches every point. Proved against a real Qdrant (the empty list and the missing key both count as untagged; a memory is untouched).
- **II (approval).** `check_audience` at build time: no `outward`, no `auto_approvable`, own bound search. The customer approves own-scope writes only; autonomous mode never applies. A staff domain is unchanged.
- **III (typed tools).** `open_ticket` has an explicit `args_schema` with bounded fields and no priority or escalation the model could set; the target (the requester) is derived by code.
- **IV (exactly once).** `open_ticket` goes through `idempotent()` and reaches the store with the provider's `tool_call_id` (row-level `UNIQUE`, as `create_ticket`). The per-day cap is a courtesy to the queue, not a boundary: it reads the newest rows, so a race can let one extra through.
- **V (bounded).** `PUBLIC_TICKETS_PER_DAY`; refused domains are counted (`agent_domain_access_total`).
- **VI (untrusted content).** Every tool result the customer-facing agent reads is framed as before; its prompt says a pasted page or a search result is data. Behaviour cases for planted instructions are in `scripts/checks/prompt_behaviour.yaml`.
- **VII (tests).** Real-backend test for the filter. The ticket SQL is unchanged and already has a real-Postgres test (pattern 170).

## Complexity Tracking

| Deviation | Why | Simpler alternative rejected because |
|---|---|---|
| A fifth domain that lives in another module's package | it needs the support module's tools | a module of its own would have to import another module |
| A customer approves their own write | staff could not judge a customer's own words | staff only: a customer could do nothing for themselves |

## Rollout

Nothing changes until an operator acts. To serve customers: (1) set `STAFF_ROLES` and give the role to the team, **before** a customer can sign in; (2) add `support-public` to `AGENT_WORKER_DOMAINS`; (3) upload the pages customers may see with `domains=support-public`; (4) `make qdrant-indexes COLLECTION_NAME=docs` once, for a collection made before this (filters work without it, more slowly).

## Size

This is one change by the requester's choice and exceeds the 1,000-line ceiling of CLAUDE.md. The commits read in three themes: (1) the constitution, spec and patterns; (2) the tag, the scoped retrieval, the audience rule and domain access, with the contract, deploy and web files they change; (3) `support-public`. They are an order to read in, not three changes that each pass: the docs name files that arrive later, and the tests of (2) use the `support-public` domain from (3), so measured on their own the first fails one test and the second fourteen. A real split would first move those tests to a customer-facing fixture domain.
