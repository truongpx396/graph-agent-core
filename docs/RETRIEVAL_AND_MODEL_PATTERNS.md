# Retrieval and model patterns

What the agent knows (documents, memories, embeddings) and which model answers. The nodes that use them are in [GRAPH_PATTERNS.md](GRAPH_PATTERNS.md); the spend side is [COST_GOVERNANCE.md](COST_GOVERNANCE.md). Numbers are shared with the other pattern documents ([index](README.md#pattern-numbers)).

| # | Lesson |
|---|---|
| 18 | Cross-session memory |
| 20 | Hybrid retrieval, rerank and cited answers |
| 24 | General-purpose ingestor with parent-child chunking |
| 33 | Memory deletion audit, age selector, retention at recall |
| 38 | Resolved model recording |
| 67 | Embedding roles and identity |
| 68 | A model-routing seam that can only advise |
| 73 | The chat model is chosen by what it does with this app's tool calls |
| 74 | Strict tool schemas are a form the model is sent, and they are off |

### 18. Cross-session memory
`remember` is the only way a memory is written (`mutating`, gated like `add_note`). Recall is automatic: the model decides to *write*, never to *read*. The memory leg of `gather_context` re-applies `Policy.lower` on every call, scoped to tenant and owner, never cached. Memories are framed like retrieved documents, and a poisoned one replays every turn until removed.
- **Not built:** an LLM-facing forget tool (`delete_by_filter` serves a data-subject-request script).

### 20. Hybrid retrieval, rerank and cited answers
`hybrid_search()` (`qdrant_store.py`) runs two Qdrant legs (dense via LiteLLM, BM25 sparse via in-process `fastembed`) fused with RRF, then reranks with a cross-encoder in the `ml-service` container. Every hit is numbered `[1]`, `[2]`...; `check_output` writes only the markers the answer actually contains, **never trusting the model's claim about what it cited**.
- **Degrades in two layers:** sparse failure falls back to dense-only, rerank failure returns the RRF order.
- **A citation links to the original** when the chunk names one (`source_url`, written only by ingestion, plain http(s) only). It goes in the citation record, never in the prompt, so the model has no address to copy or invent.
- **Bug:** the search was cut to `RERANK_TOP_K` before sibling chunks of one parent were removed, so one long passage's overlapping children could take every place. All reranked candidates are deduplicated first, then cut (they are all scored either way).
- **Performance fixes:** one Qdrant client per event loop (R03); payload indexes on `tenant`, `kind`, `owner`, `topic`, `source`, `created_at` (an existing deployment runs `make qdrant-indexes` once, R09); one shared ML-service HTTP client and a 300 s `embed_query` cache that shares concurrent requests (R10); retrieval runs in parallel with the router, and `AgentManifest.prefetch="never"` leaves it out of a domain's graph (none does today; R29).

### 24. General-purpose ingestor with parent-child chunking
`ingest_text`/`ingest_file`/`ingest_url` and `make ingest` share one chunk, embed, `build_point` pipeline (`app/ingestion/`); every item carries its tenant. Parents (~1200 chars) go to the prompt, overlapping children (~600) are embedded. Point ids derive from `(tenant, source, chunk index, content)`, so re-ingesting identical content upserts.
- **SSRF guard:** `https` only, every resolved address globally routable, no redirects.
- **Provenance on every chunk:** `title` (a fetched page's own `<title>`), `source` (the document's identity), `source_url` (where a person reads it, when there is one) and `chunking` (how it was cut). A re-embed keeps chunks as they are, so after a chunking change `chunking` says what needs ingesting again; it can't be added afterwards.
- **A short document is one chunk**, with `text` equal to `parent_text`. Every sample document used to be that short, so the demo data never showed parent-child at all; four are now summaries of real documentation pages that split into several parents and children.
- **Bug:** the first guard was a deny-list and missed `100.64.0.0/10` (where cloud metadata lives). The fetcher also let the HTTP client resolve again after checking (a rebinding window) and read the whole body before the size check. It now connects to the address it checked and streams to the limit (R20).
- **Bug:** re-uploading an EDITED document left the old chunks citable. An ingest with an `ingest_id` writes its own id space, then removes the tenant's chunks of that source from strictly OLDER ingests. "Delete whatever has a different id" was wrong: two simultaneous uploads deleted each other. `DELETE /ingest/documents` removes a document and its stored files (R18).
- **Bug:** a 78 KB uploaded PDF made `pypdf` 5 inflate 80 MB. pypdf 6 stops it with `LimitReachedError`, which is not a `PdfReadError`, so the extractor catches the base `PyPdfError`: a bad file is a failed job, never an unexpected exception.
- **Gaps:** an uploaded file's citation has no link (no route serves the original); child windows are cut at a character count, so they can start mid-word, and a child carries neither its document's title nor its section; an older upload that finishes last keeps its chunks until the next upload; the cache may quote old text for its TTL; nothing lists a tenant's documents. The **crawler's** rebinding window is not closed; its containment is the network (`deploy/README.md`).

### 33. Memory deletion audit, age selector, retention at recall
`delete_memories` requires **exactly one** selector (an ambiguous request is refused, not narrowed to "everything"), counts matches first and records every call. `Policy.lower` also ANDs a `DatetimeRange` (`MEMORY_RETENTION_DAYS`, 365) onto every recall, so an unswept expired memory is invisible.
- **Gap:** nothing calls `delete_memories` (no script, endpoint or make target).

### 38. Resolved model recording
`resolve_model` (`app/adapters/outbound/litellm/model_catalog.py`) asks LiteLLM's `GET /model/info` which concrete model serves an alias and records it as `resolved_model` on each usage event, so a silent remap behind an alias is visible.
- **Bug:** the answer was kept for the process life, so a remap was visible only after a restart. It is trusted for `MODEL_RESOLVE_TTL_SECONDS` (60); a refresh that fails keeps the last answer (see pattern 67 for what it cost retrieval).
- **Bug:** the first version was a sync `httpx.get` on the event loop at the end of every turn. It is `async` and remembers a failure for 60 s per alias.

### 67. Embedding roles and identity: a question is not a passage, and the same size is not the same space
Changing what you embed changes the space, and Qdrant cannot tell: two 768-d models accept each other's queries and return confident nonsense.
- **Two roles:** `embed_query` / `embed_document(s)` replace `embed_text`; an AST test fails if anything calls the raw client around them. `EMBED_QUERY_PREFIX` / `EMBED_DOCUMENT_PREFIX` default to empty; whether a prefix helps is measured (`make model-eval`).
- **Identity in the collection's name:** (model, vector size, both prefixes, `EMBED_MODEL_REVISION`) hashed into the physical name (`docs-1a2b3c4d`). Every read and write goes through the alias `docs-live` and compares the suffix (`qdrant_store.check_identity`). A mismatch is **refused**: a read degrades, a write fails, `EmbeddingIdentityMismatch` fires.
- **The swap:** `make reembed COLLECTION_NAME=docs` builds the new collection beside the live one from each point's stored text, verifies it and repoints the alias in ONE request; the old one is never deleted. The answer cache's index carries the hash too. `/v1/embeddings` on the ML service speaks the OpenAI shape, so a model swap there is configuration only.
- **Readable by a person:** 8 hex digits say whether two collections match, not what either holds. The collection keeps the identity as its metadata (Qdrant 1.16+), and `make vector-collections` prints it beside the configured one. Per chunk would be redundant: one collection holds one identity.
- **Bug:** re-pointing the `embed` alias at the gateway, with the app left running, went unnoticed (the resolved model was cached for the process life, pattern 38), so new-model queries searched old-model vectors. The app now re-asks within the TTL and drops the dimension and query vectors it measured with the old model. Up to that long after a re-point it still believes the old model, so switch by adding a second alias (`deploy/README.md`).
- **Bug:** neither production nor dev compose passed the prefixes or `EMBED_MODEL_REVISION` to a container (production also fixed `EMBED_MODEL`), so setting them in `.env` changed nothing there.
- **Gaps:** a switch is atomic but not zero-downtime (no dual writes, refused from the swap to the app's restart, going back rebuilds); nothing gates the swap on retrieval quality (`make model-eval` is run by hand); `--record` can describe only a collection whose name matches the current settings; a pre-identity collection is *adopted* and trusted, not verified, until its first re-embed; where LiteLLM cannot name the model, the alias name stands in (`unverified`; `EMBED_MODEL_REVISION` covers the same name re-pulled); writes during a re-embed are detected, not lost (exit 4); the default is still nomic through Ollama with prefixes off.

### 68. A model-routing seam that can only advise, from two signals and in three tiers
An operator can attach up to two more models behind gateway aliases (`chat-medium`, `chat-strong`). The router picks a tier per turn from rules over the message (`app/core/routing_policy.py`) and a label from the ML service's `route-topics` set (`POST /v1/decide`): `min(ceiling, max(rules, label))`, lowered to the highest tier that is configured and priced.
- **The risk is a second authority.** The router writes `State.model_route` (the alias that answers: `chat`, `chat-medium`, `chat-strong`) and nothing else; one test pins the single key, another runs the same mutating turn under all three tiers and asserts the same approval pause, tenant-scoped payload and `idempotent()` key.
- **Where it sits:** after moderation, cache and compaction, in parallel with retrieval; never for a refused input, a cache hit, a resumed turn or a subagent.
- **It sends** the first 2,000 characters of the current message, never tenant, principal, history or retrieved text. The answer is validated, and a missing label never cancels the rules.
- **Modes:** `off`, `shadow` (decides and counts, runs on `chat`) and `on`; `routing_policy.decide` is pure, so the evaluation harness runs the same code.
- **The route is the alias, not the tier's name.** It held "local", which stopped being true once `chat` was a hosted model. The policy and the `tier` metric label keep the names (`ROUTER_MAX_TIER=local` still means `chat`).
- **Deadlines are set by the cold call, not the warm one.** A warm label takes 30 to 60 ms; a classifier idle for 30 s took 524 ms on its first call (a laptop under memory pressure). With 250 ms per model and 0.5 s in the app, 7 of 11 turns of one chat logged `label_timeout` and stayed local, and a person types slowly enough to hit the cold path every time. Now 600 ms per model (`ML_CLASSIFY_DEADLINE_MS`) and 1.5 s in the app (`ROUTER_TIMEOUT_SECONDS`), which must stay above twice the first. The cost: with the ML service stuck, a turn can wait 1.5 s, less what retrieval beside it takes. **Not measured:** a production droplet.
- **A failing routed model is handled in `agent()`, not the gateway:** the call repeats on `chat` (`ModelRoutedTierFailing`), because a gateway `fallbacks` entry would price a model that did not serve. An unpriced routed alias steps down a tier, so the router is never why a turn is refused.
- **Bug:** a routed alias out of quota (429) was tried three times and then failed the turn. With the dev tiers on a free quota of a few dozen calls a day that is the ordinary case, so a 429 now repeats on `chat` too. The gateway's budget stop never does.
- **Bug:** a strong model that never answered took the turn with it (Langfuse trace `52e33823`). The client waits through silence as long as `LLM_READ_TIMEOUT_SECONDS`, by default the whole turn, so the fallback never got a chance. A routed call now has its own bound, `ROUTED_LLM_READ_TIMEOUT_SECONDS` (30, never more than half the turn). Silence part-way through an answer arrives as an `httpx` error the SDK does not wrap, and counts too; the page is told to discard what it showed (`retry`).
- **In dev all three aliases are free-tier Gemini** (`GOOGLE_API_KEY`, with `num_retries: 0` so the gateway does not multiply the app's retries against a daily quota; `chat` alone falls back, to a local model); in production both aliases default to `chat` until `LLM_MEDIUM_*` / `LLM_STRONG_*` are set. **Not built:** per-tenant control (set `ROUTER_MAX_TIER=local`). Dev's `chat-strong` (`gemini-4-hydrogen`) needs a gateway patch: LiteLLM signs a replayed tool call only for names containing `gemini-3`, and Google refuses it unsigned (`deploy/dev/litellm-patches/sitecustomize.py`).
- **Backup keys are priority deployments of one alias, not extra aliases** (2026-11-30). Each dev tier has one deployment per key (`GOOGLE_API_KEY`, `_BACKUP1`, `_BACKUP2`) with `order` 1 to 3, so the app, its prices and its fallbacks are unchanged: LiteLLM 1.94.1 tries the next order on any error, a 429 included, and only then `fallbacks`. Measured on the pinned image against a stub: a refused key costs about 0.1 s, but a silent Google costs the sum of the three timeouts, so `chat` has 14, 8 and 8 s (30, half a turn; a test holds it). An empty backup variable makes LiteLLM read `GOOGLE_API_KEY` again. Free quota is counted per Google project, so a backup from the same project adds nothing. `make gateway-check` walks the keys on the shipped file; `<<:` copies the first entry because LiteLLM writes each deployment's id into its `model_info`.
- **Bug:** a spent quota got no other key and no fallback. LiteLLM 1.94.1 looks for "403" anywhere in a Google error's text before it looks for a 429, and a daily-quota body ends "Please retry in 19h40m15.340370076s.": the refusal became a 403 `BadRequestError`, which a streamed call retries nowhere, `chat`'s local model included. Patched in `deploy/dev/litellm-patches/sitecustomize.py` (the HTTP status decides), and `make gateway-check` now mounts the patches and refuses keys with that wording on streamed calls. **Gap:** production's LiteLLM has no patches directory; its default endpoints are OpenAI-compatible and do not take this code path, and a `gemini/` model there would.
- **Gaps:** nothing shows routing improves an answer (the label set itself is measured, `make model-eval KIND=classifier ... DATASET=route-topics`); only the current message is read; the shorter bound does not cover a specialist whose `AGENT.md` names a routed alias (none does today); a routed model that thinks silently for longer than the bound is replaced by `chat`.

### 73. The chat model is chosen by what it does with this app's tool calls, and a sampling option can break them
Since 2026-11-28 dev's `chat` is a hosted model (`gemini-3.5-flash-lite`: 21 of 22 tool prompts, against the 19 of 19 below) and the local 7B is its fallback, `chat-backup`. The 7B was slow, and followed planted instructions in `make prompt-check` where the hosted one did not.
"Remember this" never ran `remember`: Ollama silently discards a tool call whose JSON it cannot parse. Two causes: the gateway's `repeat_penalty: 1.3` (it penalises the `":` and quote tokens a call repeats) and `qwen2.5:3b` being unreliable even without it. `make probe-tools` (22 labelled prompts) scored tool-needing prompts answered, out of 19:

| repeat_penalty | `qwen2.5:3b` | `qwen2.5:7b` | `qwen2.5:1.5b` |
|---|---|---|---|
| 1.3 (old) | 8 | 11 | 5 |
| 1.1 (default) | 13 | **19** | 12 |
| 1.0 | 15 | **19** | 12 |

- **Decision:** the local chat alias is `qwen2.5:7b` at `repeat_penalty: 1.1`. Run `make probe-tools ARGS="--alias chat-backup"` after ANY change to its model or `repeat_penalty` (it exits 1 on a dropped call, a loop, or under 90%).
- **Gaps:** 22 prompts on one machine is a screen, not a ranking; CI's small models (3b, 1.5b) score 13/19 and 12/19, a plausible cause of flaky live tests, not yet tested; the `vision` alias keeps `repeat_penalty: 1.3`.

### 74. Strict tool schemas are a form the model is sent, not the contract the app enforces, and they are off until a provider enforces them
`TOOL_CALLS_STRICT` makes `make_llm` send every tool in OpenAI strict form (`strict_tool_schema`, `app/core/tool_schema.py`). It is **off**.
- **LangChain's `strict=True` does not make a tool strict-valid:** it closes objects and sets the flag, nothing else. `strict_tool_schema` lists every property as required (optional ones nullable), closes every object and moves defaults and bounds into the description; `tests/core/test_tool_schema.py` checks every tool of every domain.
- **A missing nullable argument is filled with `None` before validation:** `qwen2.5:7b` sends only the arguments it needs, so refusing that failed 7 of 19 probe prompts and no prompt wording fixed it.
- **The word is read as the value:** the string `"null"`, `"None"` or nothing on a nullable argument is `None`. Found live: `qwen2.5:7b` sent `{"department": "null"}` for "any department", the call failed and the answer opened with an account of the error. On free text it is quieter and worse: `escalation_reason: "null"` would hand an ordinary ticket to a person. An argument that cannot be null keeps the word as text.
- **Why off:** LiteLLM's `ollama_chat` hands `tools` to Ollama untouched, and the strict form costs a little (7b 19 to 18, 3b 14 to 12, 1.5b 9 to 8). Turn it on with the change that points `chat` at a provider that enforces it, running `make probe-tools` before and after.
- **Gaps:** never run against a strict provider; strict output is not guaranteed with parallel tool calls, which the graph supports.

### 128. An empty search says when to stop
`search_docs` finding nothing answers "No relevant documents found. Search at most once more in other words, then stop searching and take your next step." The note is in the tool result, where the model reads it at the moment it decides whether to try again; `tools/display.py` still shows the person "No results".
- **Bug:** the bare "No relevant documents found." read as "try other words". Asked to draft a reply about pricing the knowledge base does not hold, a model searched 8 times ("pricing plans", "enterprise", "Pricing"), passed `MAX_TOKENS_PER_TURN` and the person got the apology; two other "Try asking" questions searched 8 times each. Measured after: one or two searches on the same questions.
- **Bug:** the first note ended "stop searching and say the knowledge base does not cover this". The model took that as the answer to the whole turn: a support question with no matching article ("my webhook deliveries keep failing with a 502") ended there, with no ticket opened (0 of 3, against 3 of 3 with the bare message). A tool result says what to do about that tool, never what the turn's answer is.
- **Gaps:** a request, not a limit: nothing counts empty searches. The turn and specialist budgets that bound a loop are in GRAPH_PATTERNS.md pattern 10.

