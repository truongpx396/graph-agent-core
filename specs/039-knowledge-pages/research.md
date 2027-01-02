# Research: Knowledge Pages

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md). The trials and outside evidence are in `docs/KNOWLEDGE_PAGES_RESEARCH.md` (#427).

## Decisions, and what was rejected

| Question | Chosen | Rejected, and why |
|---|---|---|
| Where facts and pages live | Postgres | Object storage: one decision changes a fact, the one it replaces and a page together. A graph database: one or two steps along a link are a join. Files in git: weak for tenants, roles and several editors |
| Who writes the quote | Code, from sentence numbers the model gives | The model: 95 to 100% were word for word, each has to be checked all the same, and writing them out costs output |
| What a page is | A list of accepted facts, rendered by code | Text written by a model: nobody could say which sentence has which source, or take one out |
| Who chooses the page | The model names a document's topics without seeing the pages; code finds the pages each could belong on, and a second call picks one or none (pattern 229) | Free naming alone: 113 subjects, one shared by two documents. The model alone with the list: everything on the first page shown. The list held to a shared word, else the document's title (until 2027-01-02): a contract's "FCA Hamburg" on the Hamburg office guide, and 21 of 32 pages named after a file |
| What "replaces" needs | A date, a change word or a newer version of the file | The model's word: wrong for 5 of 29 pairs |
| A line its document no longer says | Off the page at once, then a decision | Waiting for the decision: the assistants go on saying a rule the company withdrew |
| Audience of a page | Exactly its documents' tags | The narrowest of mixed documents: the page would change readers as facts come and go |
| How answers find a page | As a document in the same collection | A second search to merge: another ranking to tune, and another place for the scope to be forgotten |
| Where reading runs | A loop in the ingest worker | A container of its own: another process to run for something that is off by default |
| Links for the map | Derived from shared documents, and from facts that change or contradict each other | A links table: a second copy of what the facts already say |

## Notes

- The upload keeps the file as before (`<tenant>/<job id>-<name>`); the text's digest is kept with the document, so the same bytes sent again are not read twice.
- Two documents of one tenant read at the same moment are not compared with each other. Found while measuring; the store hands out one per tenant at a time.
