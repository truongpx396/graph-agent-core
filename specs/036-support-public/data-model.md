# Data Model: `support-public` and the Knowledge Each Domain May Read

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from the code. No table was added.

## 1. A document point

`domains: list[str]` on each point of a document, with a keyword index. Missing or empty is untagged. A memory never carries it.

## 2. The scope (`AccessScope`, `app/core/knowledge_scope.py`)

| Field | Meaning |
|---|---|
| `domains` | the tags this domain reads |
| `include_untagged` | true for a staff domain, false for a public one |

## 3. The manifest (`AgentManifest`)

| Field | Meaning |
|---|---|
| `audience` | `staff` (the default) or `public` |
| `knowledge_domains` | the tags its search reads |

## 4. The tools of `support-public`

| Tool | Tier |
|---|---|
| `open_ticket`, `add_ticket_comment` | mutating; the customer approves |
| `check_ticket_status`, `list_my_tickets`, `search_docs`, `skill_search`, `use_skill`, `ask_clarification` | read-only |

## 5. Settings and signals

`STAFF_ROLES` (empty: no check), `SUPPORT_SEES_PUBLIC_KNOWLEDGE` (`true`), `PUBLIC_TICKETS_PER_DAY` (`5`), `KNOWLEDGE_EDITOR_ROLES` (from #374). `agent_domain_access_total`.
