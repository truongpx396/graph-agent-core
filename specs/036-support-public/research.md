# Research: `support-public` and the Knowledge Each Domain May Read

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Status**: the table is the original text of the spec; the notes under it were written on 2026-12-27.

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

## Notes

- Where the filter runs: inside the Qdrant pre-filter, never after the search, for the reason [specs/002](../002-tenant-isolation-and-memory/spec.md) gives.
- The fixes this work needed first were made apart: a ticket number that reached any requester's ticket (#373), and anyone signed in changing the knowledge base (#374).
