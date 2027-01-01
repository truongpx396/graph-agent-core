# Data Model: Knowledge Pages

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md). The tables are `postgres-init/54-knowledge-pages.sql`; every key starts with the tenant.

| Table | One row is | Notes |
|---|---|---|
| `kp_documents` | one version of a document | its sentences and which begin a line (cleared once superseded), digest, domain tags, status `waiting`, `reading` (with a lease), `read` or `failed`, and what it replaced |
| `kp_pages` | a page | title (unique for its readers), domain tags, the question it was started from, the published version and the version search holds |
| `kp_facts` | a statement | its page, quote and sentence, or who said it; state, relation and the fact it is about |
| `kp_page_versions` | a published page | the lines as a snapshot, each with its document's heading: a page changes only when it is published, or when code takes a line off |
| `kp_decisions` | a decision | who, when, what; what "take back" reads |

## A fact's states

| State | Meaning | Next |
|---|---|---|
| `waiting` | nobody decided | `accepted`, `rejected` |
| `accepted` | on its page at the next publish | `replaced`, `waiting` (taken back); `gone` when its document stops saying it |
| `rejected` | not offered again | `waiting` (taken back) |
| `replaced` | shown as what the rule was before | what it was, when the replacement is taken back |
| `repeat` | another document says the same | adds a source to that fact; waits for its own decision if that fact goes |

`gone` is a flag on an accepted fact: the newest version of its document no longer says it, and it is off the page until someone decides. Kept, it becomes the editor's own statement.

## In search

| Kind | `source` | Carries |
|---|---|---|
| `document` | `page:<page id>` | the published page's text, its title and its documents' tags |
| `fact` | none | the tenant and the statement; found only by the reading |
