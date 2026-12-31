# Knowledge pages: what Javis OS's second brain teaches us, and a better one for this repo

Research and proposal, 2026-12-31, and what came of it: #426 and #427 built the plan ([specs/039](../specs/039-knowledge-pages/spec.md), patterns [224 and 225](RETRIEVAL_AND_MODEL_PATTERNS.md)). It is off by default. Javis findings come from its source (MIT licence, version of 2026-12-31) and from counts on a running install. Ideas only: no code is copied.

## The short version

- **Copy the pages, not the graph.** Javis's value is that documents are distilled into short, linked, cited pages that keep improving. Its graph is a picture of the links people or the model typed.
- **Links between documents did not help us find answers** in a test on our own sample documents. They are useful for something else: showing what conflicts, and what goes out of date when a document changes.
- **Our version keeps facts, not only text.** Each fact carries the exact sentence it came from, the dates it was true, and what replaced it. A person approves a page before anyone is answered from it.
- **Storage:** Postgres for pages, facts and links; object storage (RustFS in dev, Spaces in production, both already in place) for original files; Qdrant for search, rebuildable from the other two.

## How Javis does it

A brain is a folder of Markdown files, for one person.

| Part | How it works |
|---|---|
| Sources | Original notes, kept as they are |
| Wiki | Pages written from the sources, linked with `[[Page name]]` |
| Memory | Facts about the person and the business, one file each |
| Learning | After a chat, a model with read-only tools returns JSON; ordinary code decides what is written |
| Search | Keyword search over passages (SQLite full text), then up to six linked page names |
| Graph | A drawing: one dot per file, one line per link |
| Upkeep | A periodic check that lists orphans, broken links, contradictions and gaps, and fixes nothing |

### Worth learning

1. **The model proposes and code writes.** The learning model cannot touch a file. Code checks for secrets, injected instructions, low confidence and duplicates.
2. **The assistant's own words are not a source.** An unsourced statement by the assistant goes to a list of open questions instead of the wiki.
3. **A contradiction never overwrites.** The page keeps both views and the question is listed.
4. **Search first, then read one section.** A cut result says what was left out and how to get it. A page ranks above the raw source it came from.
5. **The index is disposable.** Only changed files are read again, and deleting the index loses nothing.
6. **Forgotten stays forgotten.** A fingerprint stops learning from bringing a deleted memory back.
7. **Every learning run can be undone**, and an answer that claims "saved" when nothing was saved is corrected.

### Where it is weak

- **The graph is thin in real use.** On the running install: 125 notes, 17 links, and 105 notes (84%) with no link at all. 72 of the 125 are skill files and 4 are wiki pages.
- **A link says nothing.** It has no type, evidence or date. Two notes with the same file name become one dot, and the second is dropped.
- **Search matches words only.** Wiki search has no embeddings, so a question in other words can miss the page.
- **Pages rarely improve by themselves.** When automatic learning meets a topic that already has a page, it files a suggestion instead of updating the page.
- **Sources are claimed, not checked.** The model labels where a statement came from. I found no check that the source contains it.
- **Old and new facts sit side by side.** A contradiction is a paragraph added to the page, with no dates, so search can return either.
- **One person, one machine.** Walls between brains exist, but not tenants, roles or per-document audiences.

## What outside evidence says about graphs

| Finding | Source |
|---|---|
| Plain search with reranking matched the best graph method on fact lookup (60.9 against 60.1). Graphs won on complex reasoning (53.4 against 42.9). | [GraphRAG-Bench](https://arxiv.org/html/2506.05690v3), novel dataset * |
| Some graph methods put 100,000 tokens or more in the prompt, against about 900 for plain search. HippoRAG 2 needed about 1,000. | Same * |
| On single-fact questions plain search led (F1 68.2 against 65.4 for the best graph method). Only about 65% of answers existed as entities in the graph. | [RAG vs. GraphRAG](https://arxiv.org/html/2502.11371v2) |
| A memory system that keeps facts with "valid from" and "valid to" dates scored 71.2% on long-memory questions, against 60.2% for giving the model the whole history, with 1.6k tokens instead of 115k. The dates are only one part of that system. The authors sell the product. | [Zep](https://arxiv.org/html/2501.13956) |
| Pages compiled ahead of time, with a plain index, work up to roughly 100 sources; past that, add search. | [Karpathy's LLM wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f) |

\* Read through an automatic summary of the paper's tables: check before quoting elsewhere.

## Today's score

Recorded on the test set of step 1: 40 documents and 48 questions, run through the search a turn really uses, reranker included. The questions were written by the implementing agent and no person has reviewed them, so treat small differences as noise. How to run it: [evals/README.md](../evals/README.md#questions-that-need-more-than-one-passage-kind-search).

**Every passage the answer needs is among the 5 the model is shown:**

| Questions about | Found |
|---|---|
| Two documents | 13 of 18 |
| A rule that changed | 8 of 8 |
| Two documents that disagree | 5 of 6 |
| A table row | 6 of 8 |
| Vietnamese | 4 of 8 |
| **All** | **36 of 48** |

What the 12 misses and the order of results say:

- **Old rules come first.** In 4 of 7 questions about a replaced rule, the old rule ranked above the new one. Both were shown, but only the text tells the model which is current. This is the case for dates on facts.
- **Our relevance floor removes right answers.** In 4 of the 12 misses the passage was in the top 5 and was then dropped for scoring below `-8`. Without the floor the result is 40 of 48. The set has no questions without an answer, so it cannot show what the floor protects against.
- **Search does not cross languages.** All 4 questions asked in one language about a text in the other failed. The 4 asked in Vietnamese about Vietnamese text succeeded.

**Splitting the question into separate searches is not worth building now.** It found 38 of 48 with the hosted model and 37 with the local one. That is too small a gain to tell from noise, and it costs one more model call for each search.

**Judging a new fact against a known one** (39 pairs: same, replaces, conflicts or different):

| | Hosted | Local 7b |
|---|---|---|
| Right label | 34 | 28 |
| Changes and conflicts noticed, of 20 | 20 | 17 |
| False alarms, of 19 | 0 | 4 |
| Called "replaces" when nothing says the rule changed, of 29 | 5 | 3 |

The last row decides a design rule: **a model's "replaces" never updates a page by itself.** Code must also find a date or a changed document version, and a person still approves.

## Earlier trials: links and reading facts

Throwaway runs on the 32 original sample documents, with our `chat` (hosted) and `chat-local` (qwen2.5:7b) models and 20 questions that each need two documents. Search was vectors plus keywords, without our reranker, so these numbers do not compare with the ones above.

**Finding both documents a question needs:**

| Documents given to the model | Search | Search, last 2 places given to linked documents (1 at size 3) | Question split into separate searches (2 runs) |
|---|---|---|---|
| 3 | 13 of 20 | 13 | 15 and 17 |
| 5 | 17 of 20 | 17 | 17 and 18 |
| 8 | 18 of 20 | 19 | 19 and 18 |

These links came from the hosted model. They added nothing at 3 or 5, and links from the local model scored one lower at every size. Splitting the question looked better here than it did in the recorded test above. On single-fact questions our recorded baseline already finds the right passage in the top 5 for 99%, on a small set.

**Reading documents into facts:**

| | Hosted | Local 7b |
|---|---|---|
| Facts found | 150 | 58 |
| Quote found word for word in the document | 150 (100%) | 55 (95%) |
| Contradictions missed, of 6 | 0 | 2 |
| False contradictions, of 10 | 0 | 1 |
| Subjects shared by two or more documents | 1 of 113 | 0 of 55 |

What this decides:

- **Quote checking works**, so code can reject what the model made up.
- **Letting the model name topics freely does not build a graph.** It made 113 subjects and only one joined two documents. New facts must be matched against the existing list of pages.
- **Use the hosted model for reading.** The local one found about a third as many facts and missed two contradictions.
- **Writing quotes out is costly:** about 12,000 tokens of output for 7,000 tokens of documents (estimated from length). The version that was built numbers the sentences and lets the model return numbers, and code supplies the quote (pattern 224 has its cost).

## The proposal

### What people get

1. **Pages.** One short page per topic, each sentence linked to its source, with "changed on" and "replaced by".
2. **A review list.** New facts, changed facts and conflicts, each with both quotes side by side. A knowledge editor accepts, edits or rejects.
3. **"What does this change?"** A new version of a document shows which facts and pages it affects. I found no equivalent in Javis.
4. **Gaps become drafts.** A line on the Unanswered list (#424) can start a page.
5. **A map with a purpose.** It opens around one page, and colour shows conflict, out of date or no source. The whole map stays available as an overview.

### How a document becomes a page

1. A person uploads a file. It is searchable straight away, as today.
2. A background job reads it with a model that has no tools and returns facts with sentence numbers.
3. Code checks the sentences and drops secrets and instructions aimed at the assistant.
4. Each fact is matched against existing pages by search. The model then says whether it is the same, a contradiction or new.
5. A knowledge editor reviews. Nothing is published without them.
6. The page is rebuilt from its accepted facts and indexed. Answers cite the page and the original.

### Rules

- Every row carries its tenant, and every query filters on it.
- A page is never shown to a wider audience than its narrowest source. An untagged document never reaches a customer-facing page.
- The assistant's own answers are never a source.
- Personal memory stays separate. A fact about a person never becomes a team page.
- Off until an operator names the domains. Model calls are metered and capped.

## Where to store it

| Data | Store | Why |
|---|---|---|
| Original files | Object storage: RustFS in dev, Spaces in production | Large, never edited, and uploads are already kept there. The content's hash is kept with each version, so a changed file is noticed. |
| Pages, versions, facts, links, reviews | Postgres | One approval changes several of these together, all or nothing. Tenant filters, history and "what depends on this?" are ordinary queries. Already backed up. |
| Search | Qdrant | Already used. Rebuilt from Postgres at any time. |
| Export | Markdown files in a zip, made when asked for | Opens in Obsidian, so nobody is locked in. |

**Why not object storage for the pages too?** S3 can protect one object from a conflicting write, but cannot change a page, its facts and its links together. Finding every page that depends on a document would mean reading them all or keeping a second index.

**Why not the others?**

- **Neo4j or another graph database:** we need one or two steps along a link, which Postgres does well. It would be one more system to secure and back up. Reconsider if a measured need for long paths appears.
- **Files in git, as Javis does:** good for one person. Weak for tenants, roles and several people editing at once.
- **MinIO:** its community edition is [no longer maintained](https://tuxcare.com/blog/minio-end-of-life/). This repo already moved to RustFS.

**RustFS is a good choice for development; keep Spaces in production.** RustFS reached 1.0 in September 2026 and is Apache 2.0, but it is young and has had many security advisories. Do not rely on its object lock for safety: advisories have covered that too. Nine advisories published on 2026-12-21 affect 1.0.7, the version our dev stack pinned; #426 moves it to 1.1.0, which fixes them. All access goes through one port, so changing store later is a settings change plus a copy.

## Order of work

The steps were planned as six pull requests and built in two.

| Step | What | Done when |
|---|---|---|
| 1 | Test set: questions needing two documents, changed facts, conflicts, tables and Vietnamese. Today's score, and a trial of splitting questions. | **Done:** the baselines are recorded |
| 2 | Tables, the reading job and the checks. Drafts only; no answer changes. | **Done** (#426): a model that compared 268 facts with their quotes doubted 3, and all three held |
| 3 | Pages and the review list in the web client | **Done** (#427): an editor can accept, reject and undo |
| 4 | Published pages in search and answers | **Built, goal half met:** no worse on single-fact questions (46 of 46), but not better than step 1's baseline: 36 of 48 both ways |
| 5 | "What does this change?", conflicts, gaps and the map | **Done** (#427) |
| 6 | Drafts from settled team conversations | **Done** (#427): only what a person wrote, named after them |

Two small search changes are worth a trial of their own, before or beside the rest: the relevance floor (it needs questions with no answer added to the set first), and an embedding model that handles Vietnamese and English together.

Using links to answer questions is not in the plan. It gets a trial of its own, and stays only if it beats the baseline at the same context size.

## Risks

- **Review becomes a chore.** Group facts by document, hide exact repeats, and measure how many are accepted unchanged.
- **A page loses detail.** The original passages stay searchable, and the page links to them.
- **Small test.** 40 clean documents, only one of them long, and questions no person has reviewed yet. Real PDFs are not covered: the set starts from text, so mistakes made while reading a PDF do not show.
- **Overlap with open PRs.** #424 and #425 touch the same settings, constitution and docs. Settle those first. The pages have a constitution change of their own (5.2.0).
