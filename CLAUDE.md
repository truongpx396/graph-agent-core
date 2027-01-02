# CLAUDE.md

Graph Agent Core: a production-shaped, multi-tenant, multi-domain LangGraph RAG agent. LiteLLM
proxy → any OpenAI-compatible LLM (Ollama in dev), Qdrant, Postgres, Redis Streams, Langfuse,
FastAPI. Seven example domains (Ecorp, support, ops, sales, the customer-facing support-public, finance and assistant, which acts through the accounts a person connected) run on one unmodified graph. Python 3.13.
Finance is a payment-control assistant for a bookkeeping firm (a vendor's bank-change email held, a payment batch screened, the bank statement read against the books). It was built in `finance-agent`, a copy of this repository, and merged back with its history (`docs/ORIGIN.md`; its design is `docs/FINANCE_CONTROL.md`). The rule it is built around: the model never produces or changes a number, deterministic code does (`app/domains/finance/rules/reconciliation.py`), and what it cannot place is left for a person.

Read these before changing behavior; they hold the reasoning this file deliberately omits:
- `docs/ARCHITECTURE.md` — the hexagonal layout: rings, the ports and their adapters, the dependency rule and the tests that enforce it, how to add a port, and what is not done.
- `docs/ARCHITECTURE_DIAGRAMS.md` — the whole system as Mermaid maps: runtime topology, the rings, the graph, and a sequence diagram for each critical flow (a turn, sign-in, approval, exactly-once, crash reclaim, retrieval, cost, ingestion, MCP, start-up). Start here for the big picture.
- `.specify/memory/constitution.md` — the non-negotiable rules. Principles I, II and IV
  (tenant isolation, mandatory approval, exactly-once side effects) are NON-NEGOTIABLE.
- `docs/GRAPH_PATTERNS.md` — the graph's own patterns, each with the real bug that motivated it; "Extending Further" is
  the honest list of what is and isn't built. The other lessons live in one document per concern, all sharing one number
  sequence that is never reused (74, 86 and 87 each ended up in two documents: cite the other with its file;
  `docs/README.md` maps every number): `docs/RUNTIME_PATTERNS.md` (queue, workers, pools, metrics),
  `docs/ACCESS_PATTERNS.md` (the front door, identity), `docs/CHANNEL_PATTERNS.md` (CLI, Telegram, Slack),
  `docs/TOOL_PATTERNS.md` (data tools, MCP, sandbox, web search), `docs/RETRIEVAL_AND_MODEL_PATTERNS.md` (memory,
  retrieval, embeddings, model choice and routing), `docs/COST_GOVERNANCE.md` (the spend meter and caps),
  `docs/ENGINEERING_PATTERNS.md` (settings, tests, builds, measurements),
  and the billing package keeps its own (`packages/billing/docs/PATTERNS.md`, see the constitution's
  "Self-contained packages").
- `docs/PRODUCTION_REVIEW.md` — the work orders from the 2026-11-13 review (R01 to R35), each with its evidence, the change, the tests and the docs to update; the evidence the pattern files leave out is here. Most are done; **R12, R19 and R34 are open**. Pick work from its table; mark the row done in the PR that closes it.
- `docs/INTEGRATION.md` — how another system drives the runtime; its adapter and tables are tested, and `tests/contract/` holds the event sequences it describes.
- `README.md` — architecture, make targets, testing tiers. `docs/WORKER_CONCURRENCY.md` — worker sizing.
  `docs/BILLING_INTEGRATION.md` — the app's side of the billing seam; everything else about billing (patterns,
  runbook, roadmap, specs) is in `packages/billing/`.

## Commands

The Makefile assumes an activated venv: `source .venv/bin/activate`. It holds the shared settings, `make help` and the includes; the targets are in `make/`, one file per topic: `stack.mk` (start, stop, reset,
observability), `data.mk` (models, the vector store), `host.mk` (the app's processes on the host), `gateway.mk` (the front door and its checks), `droplet.mk` (the dev stack on one droplet), `test.mk` (tests, lint, load tests, smoke), `evals.mk`, `web.mk` (the web client),
`security.mk` and `admin.mk` (back-office commands). `make help` groups them by `##@ Topic` markers. Every rule is phony by computation, so a new target needs no list entry. The env-example test scans `.mk` too.

```bash
make lint            # ruff check .          (CI gate)
make lint-workflows  # actionlint, zizmor, shellcheck (CI gate; pip install -r requirements-lint.txt)
make compose-check   # `docker compose config` on every project; `monitoring-check` runs promtool and amtool (CI's `config` job)
make typecheck       # mypy --strict over app/ scripts/ the two packages and ml-service (CI gate)
make openapi         # rewrite openapi.json and services/ml-service/openapi.json from the code; a test fails while they are stale (authlimit's is hand-written, tested by Go)
make openapi-breaking # oasdiff against origin/main (CI's `openapi` job); a deliberate break is one entry in .github/openapi-breaking-ignore.txt and needs a new major version
make openapi-version  # fails a change to an OpenAPI contract that did not raise info.version (scripts/tools/openapi_version.py)
make test            # pytest -n auto -q — hermetic, no services needed (CI gate); then each package's own tests
make test-billing-package   # only the package's hermetic tests, from its directory (the app is not on the path); test-connections-package likewise
make contract-record        # re-record tests/contract/recordings after a deliberate change to what a client receives (part of `make test` otherwise)
make appdata-migrate        # bring an existing database up to the schema the app reads (`make up` does it too)
make billing-migrate        # apply the billing package's schema scripts to an existing database (billing-migrate-status: read-only)
pytest tests/core/test_tool_idempotency.py::test_name -q   # one test; marked tiers are skipped by default
make test-integration  # real Postgres/Redis/Qdrant via testcontainers — needs Docker, not `make up`
make test-live         # real Ollama + full stack + Playwright — needs Docker
make up                # docker-compose infra (needs a native Ollama on the host, see README)
make serve             # FastAPI on :8000 (web UI at / once `make web-build` has built web/; containers serve it from `web` instead)
make web-dev           # the web client in web/ on :5173 against that API (needs Node; `make web-check` is CI's `web` job)
make web-image-check   # build the web client's image and check what it serves (needs Docker)
make reembed COLLECTION_NAME=docs   # rebuild a vector collection under the current embedding identity, swap atomically (ARGS=--dry-run first)
make agent-worker      # queue consumer for the Ecorp domain (AGENT_WORKER_DOMAINS=support,ops picks others; agent-worker-all serves every domain)
make chat              # CLI agent; chat-hitl adds approval prompts (turns go through the queue: run `make agent-worker` too)
```

`make eval`, `promptfoo`, `garak`, `deepeval`, `test-sandbox`, `test-provider-sandbox` need live models or services and
are manual by design. Run `make eval` + `make promptfoo` after a prompt, model-alias or
retrieval change. Run `make prompt-check` (~5 min) before and after any change to a prompt, a tool description or
`app/core/prompt_rules.py` (`ARGS="--out before.json"`, then `ARGS="--compare before.json"`): it is the only check that sends each
domain's real prompt and tools. Dev's `chat` is hosted, so it and `make probe-tools` need `make up` and spend that quota
(`ARGS="--alias chat-local"` runs them on the local model). `make model-eval KIND=embedding|reranker|screen|classifier|search|facts CANDIDATE=<name>` is the same kind of tier for a
*model swap*: it judges a candidate against the recorded baseline (`evals/README.md`), and `make model-eval-verify`
needs no model or network. Run it before changing an embedding, reranker or screening model, and read the report's
`controls` first. The last two judge no single model: `search` runs a turn's own document search on questions that need several passages, and `facts` asks a
model what a new fact does to a known one (the test sets of `docs/KNOWLEDGE_PAGES_RESEARCH.md`); run `KIND=search CANDIDATE=baseline-as-candidate` before and after a retrieval change. The routing classifier has one more manual target, `make router-label JUDGE=<alias>` (score the local and strong
model's answers, the outcomes any router is judged on); there is no head trainer (`evals/README.md`). A label set (the choices
`POST /v1/decide` picks between) has `make labelset-calibrate CANDIDATE=labelset-<model>`, which chooses its "none of these" cutoff for one
model on a dev split, and is judged with `make model-eval KIND=classifier CANDIDATE=labelset-<model> DATASET=route-topics`.
`make reembed COLLECTION_NAME=<c>` rebuilds a vector collection under the current embedding identity and swaps it in atomically; run
it after changing `EMBED_MODEL`, the prefixes or `EMBED_MODEL_REVISION`. Don't run `make clean`, `clear-*`, or `restart-all` without being asked —
they delete volumes or kill running processes.

## Where things live

- `app/agent/` — the agent, in four packages and one file. `graph/` is the LangGraph: `state.py` is the leaf
  that holds `State`, `STATE_SCHEMA_VERSION` and the budgets; `build.py` is the one builder (`build_graph`,
  with a `GraphProfile` and `GraphDeps`) and the only module that imports every node; `core.py` the turn-entry
  gates; `routing.py` is `graph_edge_route_after_agent`/`graph_node_check_output`, whose reasons are the registry in `output_checks.py`;
  `hitl.py` is the approval gate, the rest are one concern each. Names are a rule (docs/GRAPH_PATTERNS.md "Naming", held by
  `tests/agent/graph/test_graph_naming.py`): `graph_node_<node>` (factory `make_graph_node_<node>`) is the function of the node registered as
  `"<node>"`, and `graph_edge_route_after_<node>` the router of that node's conditional edge. The registered string is the node's identity and
  `EDGE_CHANNEL_NAMES` the edge's, so renaming a function never moves a checkpoint. `runtime/` is the durable singleton and the
  streaming turns (`core.py`, `stream.py`) plus the session directory. `tools/` is `builtin.py` (the tools
  several domains share, with `SHARED_TOOL_CAPABILITIES`), `idempotency.py`, the skill and subagent catalogs
  (one shared `frontmatter.py` loader) and `run_subagent`. `cost/` is the spend meter and caps
  (`docs/COST_GOVERNANCE.md`). `AgentManifest`/`DomainPlugin` (the plugin contract) are in `app/ports/outbound/domains.py`. Outside `app/agent`, a domain imports only `app.agent.tools` and a driving adapter only `app.agent.runtime` and `app.agent.cost` (`tests/core/test_architecture_layers.py`).
- `app/domains/finance/` — the finance domain (built in the `finance-agent` copy, `docs/ORIGIN.md`): the pure rules in `rules/` (`reconciliation.py` the matching, and the statement, invoice and payment-file readers: standard library only, so the same decisions run in a tool, a job, a script and a test; `tests/domains/finance/rules/test_the_rules_stay_pure.py` holds it, and the layer test treats `rules/` as the kernel's ring, which is why scripts may import it), and the module over the tenant's ledger (`ports.py`, `store.py`, `usecases.py`, five read-only tools, two approved writes (a hold and its release), three playbooks in `skills/`, `postgres-init/39-finance-ledger.sql`). `scripts/jobs/finance_jobs.py` is the one container (`make finance-jobs-up`) that starts the finance work on its own: it reads a drop folder in MinIO (`finance_drop.py`), runs the mail watcher and starts the daily bank check (pattern 195); `ENABLED_DOMAINS` hides the example domains (pattern 194). `scripts/tools/finance_sample.py` makes a seeded month with the right answer for every line and scores the rules on it (a regression guard, not an accuracy claim); `make finance-load TENANT=ecorp` loads it.
- `app/domains/{ecorp,support,ops,sales}/` — each is a **module** (and `app/domains/support-public/` is the data of a fifth *domain* that lives in the support module: its `prompt.md` and `skills/`, no code; `support/public.py` and `public_tools.py` are its manifest and tools, docs/ACCESS_PATTERNS.md 171 and 172) (`docs/ARCHITECTURE.md`, "The business modules"): `prompt.md` (its system prompt, pattern 114) + `domain.py` + `tools.py` + `display.py` (how a person is told about each tool, pattern 118) + `store.py` + `ports.py` (its repository port), and
  `registry.py` looks them up by name. A module imports no other module (`app/domains/shared/` holds `policy.py`, `sandbox_session.py` and `web_search.py`, which they share), and code outside
  `app/domains/` imports only its `domain`, `usecases` and pure `rules/` (`tests/core/test_architecture_layers.py`). Ecorp is the default but has no standing in the graph: `build_graph`
  requires a manifest and a domain. A new use case follows that shape; it never forks `build_graph()`. A domain's skills and subagents are
  its `skills/<name>/SKILL.md` and `subagents/<name>/AGENT.md` (the agent's own catalogs, not Claude Code's): the folder is the owner, there is no
  `domains:` tag, and `app/domains/shared/skills/` would hold a skill every domain can follow (none today: each skill needs a tool only some domains have, and `tests/domains/test_skills_name_only_tools_their_domain_has.py` checks it); a subagent always belongs to one domain.
- `deploy/` — what runs the processes, one directory per environment with the same file names: `dev/` is the local stack, `prod/` the two droplets. In each, `docker-compose.yml`
  is the entry and only `include`s the parts: `infra.yml` (Postgres, PgBouncer, Redis, Qdrant, LiteLLM, ...), `app.yml` (what this repo builds: the API, the web client, the workers, the ML service, the MCP gateway),
  `gateway.yml` (Caddy, authlimit, Casdoor) and `collectors.yml` (exporters and agents; a part in prod, in dev an overlay of only the three database exporters, the services that need the app's network); `observability.yml` is a project of its own (dev's holds the agents that feed it too, and SonarQube, profile `quality`); each has its `litellm-config.yaml`, a `caddy/Caddyfile` and a `tools.yml` (the crawler: dev's is part of the project, with the sandbox server; prod's is an opt-in overlay). Dev adds `hosted-llm.yml` (an overlay: a hosted LLM,
  for the dev droplet), `droplet.env.example`, `loadtest.yml` and `litellm-patches/`; prod adds `compose.sh` (compose on the project plus the crawler overlay when `.env` says `CRAWLER_ENABLED=true`, at the released image tag), `release.sh` (one release on the app droplet: pull, billing schema check, `appdata-migrate`, up, health; CI's `deploy.yml` and a manual rollback run it), `crawler-firewall.sh`
  (the crawler's host firewall; `compose.sh` refuses to start the crawler without it), `backup.sh`, `prod.env.example` and `observability.env.example`. `shared/caddy/gateway.caddyfile` is the front door's routing, imported by both Caddyfiles: change it once (pattern 98). `images/` (the sandbox image builds) and
  `terraform/{prod,dev}/` (the droplets, one root per environment over a shared `cloud-init.tpl.yaml`; dev is the whole stack on one droplet; `deploy/README.md` is the runbook) are not per environment. Every path in the compose files, the `include` paths too, is relative to the repo root, so run compose via the
  Makefile's `COMPOSE` or with `--project-directory .`; a bare `docker compose up` fails with "no such file". The app's `Dockerfile` stays at the root (build context).
- `services/` — what runs as its own process and owns its Dockerfile, dependencies and README: `authlimit/` (below) and `ml-service/` (rerank, prompt guard, `/v1/embeddings`, label sets: the `ml_service/` package, `models.toml`, `labelsets/`; built with its own directory as the context, on the test/mypy path but not installed). `packages/` is the other kind: a library the app imports.
- `app/adapters/inbound/` — the DRIVING side, where something outside calls the application (`docs/ARCHITECTURE.md`); leaves, nothing imports them. `api/` is FastAPI (`routers/`, `deps.py`, `identity.py`, `health.py`; `web_auth.py` serves the built web client from `web/dist`). `channels/` are the CLI (`cli/`), the Telegram bot (`telegram/`) and the Slack approvals bot (`slack/`), clients of the chat API through the front door (`door.py`, with the sign-in in `oauth.py`); `tests/adapters/inbound/channels/test_channels_use_the_door.py` holds that they never reach the queue or the graph (docs/CHANNEL_PATTERNS.md 89, 91; specs/020). The bot's own parts, in `telegram/`, are `bot.py` (the flow), `approvals.py` (the buttons), `inbox.py` (where updates wait and the per-chat dispatcher), `server.py` (its webhook and link pages) and `link.py` (account linking): docs/CHANNEL_PATTERNS.md 92 to 94, specs/021. The Slack bot's own parts, in `slack/`, are `signature.py` (Slack's request signature), `server.py` (the signed listener and the link pages), `bot.py` (the flow), `approvals.py` (the record, claim and shown-marker), `link.py` and `api.py`: it only carries an approval to the person who owns it, as a direct message with buttons, and a worker tells it through the `approval_hints` port (docs/CHANNEL_PATTERNS.md 139, specs/030). `workers/` are the queue consumers (`agent_worker.py`, `ingest_worker.py`) and own their Redis Streams code (`streams.py`, `ingest_streams.py`); the API is the only producer. `mcp/` publishes MCP (docs/TOOL_PATTERNS.md 21, 28, 78; docs/ACCESS_PATTERNS.md 82): the two servers (`server.py`, `ops_server.py`) are `build_server(identity)` factories that over stdio act for their **launcher's** identity (`MCP_TENANT`/`MCP_PRINCIPAL`), over HTTP (`gateway.py` + `gateway_auth.py`, the `gateway` compose profile, specs/017) for the verified OAuth 2.1 token of each request, and never for a tool argument; the gateway never reads the launcher's environment, and no write tool or sandbox is behind it (Principle II). `app/ingestion/` is the ingest pipeline (chunking, extractors, the ingestor) the upload route and the ingest worker run: application code, over the `Embedder`, `DocumentWriter` and `PageFetcher` ports.
- `integrations/<system>/` — what another product loads or runs to drive this runtime, in that product's language (today `paperclip/`, a TypeScript
  adapter Paperclip loads into its server: specs/027, CHANNEL_PATTERNS.md 131). A client of the HTTP API through the front door and nothing else: it
  imports nothing from `app/` and reads nothing of this repository at run time (`tests/core/test_paperclip_adapter_boundary.py`); its tests replay
  `tests/contract/recordings/`, so a changed recording runs its CI job too. `cd integrations/paperclip && npm ci --ignore-scripts && npm test`.
- `services/authlimit/` — the edge authentication and rate-limit service (specs/018), **the only Go in the repo**: a self-contained module (own tests, Dockerfile, CI job) that Caddy asks about every request before the chat API and the MCP routes. It verifies the Casdoor token offline, charges per-tenant and per-person token buckets in Redis, refuses revoked people, and mints a 30-second signed identity. A system with its own users is not given accounts: an operator registers it (`AUTHLIMIT_PLATFORMS_FILE`), it signs a short token with its own key, and what it may reach and whether it may approve are the registration's (specs/026, pattern 126, constitution 2.0.0 Principle II). A request that carries no token and cannot (the sign-in credential endpoints, the payment webhook) is charged to its network address instead (`/v1/limit/<name>`, `address_limits` in `routes.json`). It imports nothing from `app/` and `app/` imports nothing from it (`tests/core/test_authlimit_boundary.py`); they share only the contract, `testdata/auth-vectors/` and two JSON registries. The API's side of the seam is `app/platform/internal_identity.py` (the verifier) and `app/adapters/inbound/api/identity.py`: `AUTH_MODE=identity` (the default) trusts only the identity the door signs and ignores `X-Tenant-Id`/`X-Principal-Id`; the hermetic tests and `.env.example` choose `headers` explicitly. `make authlimit-test`; `make authlimit-smoke` (needs Docker; `ARGS="--upstream api"` after `make authlimit-up-app` runs it against the real API); `make authlimit-web-check` (the web page in a real browser). Constitution 1.4.0, "Non-Python services"; docs/ACCESS_PATTERNS.md 84, 85, 86, 97, 98, 103; docs/ENGINEERING_PATTERNS.md 86, 88.
- `app/adapters/outbound/` — the DRIVEN side, one package per technology, each implementing a port: `postgres/`, `litellm/`, `mlservice/` (the client for the ML service), `gmail/` (the read-only mailbox source, scope `gmail.readonly`), `mailpit/` (the mail demo's source over a local sink; `app/bootstrap.py` refuses it unless `ENVIRONMENT=dev`), `web/`, `notify/`, `minio/`, `crawl4ai/`, `qdrant/` (the vector store and memory deletion), `redis/` (the answer cache, the producer side of the Streams queues, and the hint bus: Pub/Sub that tells an open page a turn started, specs/035) and `embeddings/` (`embeddings.py` has two roles, `embed_query` and `embed_document(s)`; `embedding_identity.py` is what a collection's vectors were made with, and `qdrant_store.py` refuses to mix two: pattern 67). `mcp/` is the client side: `client.py` consumes a remote catalog (pinned by hash, scrubbed then bounded) over `connection.py`'s one long-lived connection per server, which never replays a call that may have run, and `sandbox_tools.py` is the sandbox bridge. The app is on `mcp` 2.x (servers on `MCPServer`, client on `ClientSession`); the bridge, `opensandbox-mcp` 1.1+, is the first release that supports it. Never imports `inbound/`.
- `app/ports/`, `app/adapters/`, `app/bootstrap.py` — **ports and adapters** (`docs/ARCHITECTURE.md`). `app/ports/outbound/` holds the
  Protocols the application needs (cost, models, llm, sessions, idempotency, checkpointing, retrieval, classification,
  screening, web, notify, notices, sandbox, jobs, storage, mail, domains; a domain's own repository port is `app/domains/<d>/ports.py`), each with a `Slot` the application reads at call
  time (`ticket_store.get().get_ticket(...)`; unbound raises `PortNotBoundError`). `app/adapters/outbound/<technology>/`
  implements them; a domain's `store.py` is the one adapter that stays in its domain.
  `app/bootstrap.py::adapters()` is the one table of port to adapter; every entrypoint calls `wire()` first. In `app/agent` and
  `app/domains` import no infrastructure client (psycopg, redis, qdrant_client, openai, httpx, ...) and no adapter:
  `tests/core/test_architecture_layers.py` fails the build. Tests bind a fake with `Slot.overriding` (`tests/fakes/`).
- `app/core/` — what every package may use and that depends on none of them: `prompt_rules.py` (the rules every agent's system prompt ends with, pattern 114), config, `log_context.py` (the ids every log line carries), `spans.py` (OpenTelemetry spans: where time went) and `llm_tracing.py` (the Langfuse client: what the model saw), which share one trace id (RUNTIME_PATTERNS.md 113), security (`SecurityCtx`, `AccessScope`, the verified `roles` and `author_label`), `session_access.py` (who may read, send, answer, stop or delete someone else's conversation in a domain the operator declared shared, or one created as the team's by a system run: one pure default-deny `decide`, specs/031 and 032, docs/ACCESS_PATTERNS.md 140 to 145), `system_runs.py` (the pure half of a pipeline's agent turn: the closed form, the derived thread id, who may start one; specs/032, constitution 5.0.0),
  metrics, errors, scrubbing, resilience, `gateway.py` (the identity the gateway is told) and `moderation.py`, and what every
  tool runs through: `tool_runtime.py` (timeout, scrub, fail-closed ctx) and `tool_idempotency.py` (the exactly-once guard). A
  module belongs here when it imports nothing from `agent`, `domains`, `api` or an adapter, and no infrastructure client. The
  The process plumbing is not here but in `app/platform/` (`sql_store.py`, `self_healing_pool.py` (the pool both databases use: it replaces its dead connections after the first one fails, R25), `redis_client.py`, `internal_identity.py`, `telemetry.py`, `client_spans.py` (the Postgres, Redis and HTTP spans, and what of them may leave the process, pattern 113), `profiling.py`, `logging_config.py`, `job_runtime.py`, `worker_heartbeat.py`: the queue workers' proof of life, a file the container's health check reads): it opens a connection, a socket or a file, so it is adapter-side (`docs/ARCHITECTURE.md`), and the application may not import it.
  The containers reach the app's two databases through PgBouncer in transaction mode (specs/022, `docs/WORKER_CONCURRENCY.md`): every pool passes
  `POOLER_SAFE_CONNECTION_KWARGS` (no prepared statements), and no SQL may keep state on a session (`tests/core/test_pooler_safe_sql.py`).
  `profiling.py` pushes CPU profiles to Pyroscope when `PYROSCOPE_SERVER_ADDRESS` is set (off otherwise, never raises).
- `packages/billing/` — the credit wallet, payment webhooks, the billing half of a usage meter (rate, record,
  debit, export), the credit gate and operator CLIs as an independent package (`credit_billing`, src layout,
  own pyproject/tests/schema/alerts/docs/specs). It imports nothing from `app`; the app reaches it only through
  `app/billing_integration/port.py` and carries no billing logic of its own (it hands over six plain fields per
  model call and asks one question per turn); a test on each side enforces it, and one scans the app for any
  billing vocabulary. Edit the package, not the copies: `postgres-init/20-`, `22-`, `24-` and `25-`, the
  package's alert rules in `observability/prometheus/alerts.yml` and its dashboard panels are guarded by
  `tests/core/test_billing_package_copies.py`. Found by path (Makefile `PYTHONPATH`, pytest `pythonpath`);
  not in the lock file. The agent's own meter (`usage_events`, its caps, its gateway reconciliation) stays in `app/agent/`.
- `packages/connections/` — connected apps (specs/038, whose docs moved here: `packages/connections/specs/038-connected-apps/`), the second
  independent package (`connected_apps`), built one delivery PR at a time; so far settings, the host seam (`configure`), the vault (Fernet over `CONNECTED_APPS_KEYS`), the store,
  the connect flows, `runner.py` (one tool call), and the five Google apps, Notion, Slack, the Slack bot, Telegram and a Facebook Page: what a tool is in `catalog/`, what runs it in
  `providers/` (TOOL_PATTERNS.md 206, 209, 210, 213, 214, 219, 220), bound by `app/domains/assistant/`, a module with no store of its own. It
  imports nothing from `app`; the app reaches it only through `app/connections_integration/` (which wires it to the appdata pool
  and Redis), `app/core/config.py` inherits its settings, and no module that defines a tool imports either
  (`tests/connections/test_connections_core_boundary.py`, and `packages/connections/tests/test_boundary.py`). Edit the package's
  `sql/001-connections.sql`, not its copy `postgres-init/50-connected-apps.sql` (`tests/core/test_connections_package_copies.py`).
- `postgres-init/NN-*.sql` — numbered schema; auto-runs on a fresh volume only. An existing one gets the re-runnable app scripts listed in `deploy/shared/appdata-migrate.sh` on every `up` and release (ENGINEERING_PATTERNS.md 125); a new script goes on that list.
- `app/knowledge/` — knowledge pages (specs/039, docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224 to 229): application code over the `KnowledgeStore` port. `reading.py` (a document becomes facts: a model with no tool names sentences by number, `app/core/knowledge_pages.py` checks each and copies the quote, search finds the nearest known fact, a model says same, replaces or conflicts, code checks that too; the model names topics freely, and `file_topics` puts each on the page about the same subject out of those code found possible, or none, and `by_chapter` splits a page too long to read: pattern 229), `facts_index.py` (the facts' search copy, points of kind `fact`) `drafts.py` (facts out of what PEOPLE wrote in a settled conversation, for an editor who asks; nothing kept until they pick) and `pages.py` (publish, the page's own search copy as a document `page:<id>`, export). The ingest worker hands it each upload and reads beside them (`_pages_loop`); a knowledge editor decides over `/v1/knowledge/...`. Nothing is on a page without a person (constitution 5.2.0, Principle VI); a new version of a document takes what it no longer says off its pages at once. In a search a page has its own places and takes no document's (`_with_pages_beside`). The web pages are `web/src/features/knowledge/`: a page is an article with a separate edit address, and `app/core/knowledge_text.py` makes a document readable again from its sentences.
- `app/mailbox/` — the team-mailbox watcher's pipeline (specs/033, docs/RUNTIME_PATTERNS.md 147, TOOL_PATTERNS.md 148, RETRIEVAL_AND_MODEL_PATTERNS.md 149): application code over the `MailSource` (read-only) and `MailStore` ports. `checks.py` (named flags and a risk, pure), `classify.py` (one metered call with no tool and a closed answer), `routing.py` (pure: hostile starts nothing, the route table, the labels), `watch.py` (one pass: list, store with the cursor, fetch, check, classify, route, start, tell, forget). `scripts/jobs/mail_weekly_review.py` (`make mail-review`) starts the Monday review as a system run in ops with the ISO week as its reference (RUNTIME_PATTERNS.md 153). `scripts/jobs/mail_watch.py` (`make mail-watch`) is the cron process around it: it signs in once per run as the system-run service account and calls `POST /v1/system-runs` through the front door, never starts a run itself, and never retries a refused sign-in. The agent reads a message only through `read_mail` and `count_similar_mail` (`app/domains/shared/mail_tools.py`, `read_only`, callable only by the runner and the domain's approvers, pattern 150), and the weekly review reads the week through three ops tools (`app/domains/ops/mail_review.py`, pattern 152); the playbooks are skills of support, ops and sales; every write a run wants waits for an approver (Principle II). `scenarios/mail/` is the catalog of test emails as data (specs/034: what each is and what it should cause), replayed through the real parser and pass by `tests/mailbox/test_scenario_catalog.py`, and sent to Mailpit through the real watcher by the demo (`make mail-demo*`, `scripts/tools/mail_demo.py`, development only, never answers a pause); a case that shows a gap carries `known_gap`, and the replay fails once the gap is closed and the line is still there.
- `scripts/` — run as `python -m scripts.<group>.<name>`: `jobs/` (scheduled one-shots), `checks/` (against a live stack or model: smokes, probes, `eval`), `tools/` (operator and developer CLIs); `model_eval/` and `ai_review/` are packages.
- `observability/prometheus/alerts.yml` — alert rules over `app/core/metrics.py` metrics.
- `scripts/model_eval/` + `evals/` — the model-evaluation harness and its frozen data: `evals/{candidates,datasets,baselines,sources}`
  hold what can be evaluated, the versioned sets, the recorded result of the model in use today, and the text the sets are built
  from. Datasets are frozen (a manifest records every file's hash; change one by adding `v2/`), and a baseline is immutable.
  `services/ml-service/labelsets/*.json` are the label sets that service serves (specs/015; the README beside them is the format and the rules).
  `app/adapters/outbound/embeddings/embedding_identity.py` is what makes mixing two embedding models' vectors impossible (a collection records its model,
  dimension, prefixes and revision, and the app refuses to read or write one that disagrees); `app/core/routing_policy.py` (the rules, the label table and
  `decide`: pure, the evaluation harness runs it too), `app/adapters/outbound/mlservice/classification.py` (the client for the ML service's label sets) and
  `app/agent/graph/model_route.py` are the router's whole footprint in the app, and it can only write `State.model_route`.
- `promptfoo/` — the prompt checks: its `package.json`, lock file and `node_modules`
  live here, so every `npm`/`npx` runs from this directory (`make promptfoo` does that). The root stays Python-only.
- `web/` — the web client (React, TypeScript, Vite, Tailwind, TanStack Query, Zustand, oxlint; specs/023, constitution 1.5.0 "Web client"). Its own image and `web` service (`web/Dockerfile`, `web/server/`, RUNTIME_PATTERNS.md 116) serves `/` and `/static/assets/`, on http://localhost:8085 or behind the front door; under `make serve` the API serves `web/dist` instead (`make web-build`). The sign-in tag has those two writers, held equal by `web/server/testdata/agent-auth.json`. Feature modules that do not import each other except along the edges `web/src/test/architecture.test.ts` lists; types generated from `openapi.json` (`make web-api` after `make openapi`, or CI's `web` job fails). `web/README.md` has the rules, and the ids and class names the browser tests rely on.
- `.github/` — CI/CD (patterns 106, 107). `workflows/ci.yml` runs on every PR and on main; the one required check is `ci-ok`, so **a new CI job goes in its `needs`**. On main it publishes the four images, tags `:latest` and calls `deploy.yml` (off until `DEPLOY_ENABLED`). `security.yml` (also weekly), `llm-evals.yml` (nightly deepeval and red team) `ai-review.yml`, and the by-hand `zap.yml` and `strix.yml` are the rest; shared steps are composite actions in `actions/`. CI calls make targets rather than repeating commands. Tool pins live in `requirements-lint.txt`, `requirements-test.txt` and `requirements-deepeval*.txt`.
- `bruno/` — the HTTP API as a Bruno collection (text `.bru` files, no Node project: `bruno/README.md`). A new or changed endpoint gets its
  request in the same change, a tag from `app/adapters/inbound/api/openapi.py` and a `make openapi`; `tests/adapters/inbound/api/test_bruno_collection_matches_api.py` fails on a route, body field, header or variable that drifted.

## Working rules

- Any new `mutating`/`outward` tool needs the full checklist in
  `.claude/rules/side-effect-tools.md` (capability tier, ctx check, `idempotent()`, row-level
  uniqueness, tenant-scoped SQL, tests). Don't add one without it.
- Tune a limit or flag through `app/core/config.py` `Settings` and add it to `.env.example`.
- A new external system (a store, a service, a provider) is a port in `app/ports/outbound/`, an adapter, and one entry in `app/bootstrap.py::adapters()`; never an import of its client in `app/agent` or `app/domains`. A new entrypoint calls `wire()`. Both are tests, not conventions (`docs/ARCHITECTURE.md`, "Adding something").
- A broad `except Exception` that swallows needs `# noqa: BLE001 - <reason>` (one that re-raises needs
  no `noqa`, only the reason as a plain comment); every `# type: ignore[...]` and `# noqa` carries a
  reason. `ruff` (`RUF100`) and `mypy` (`warn_unused_ignores`) fail the build on one that no longer
  suppresses anything. Comments explain *why* (the failure that motivated the code), not
  what; keep them short, point at the bug or pattern number, and leave the long reasoning to the
  pattern docs.
- A bug fix lands with a regression test that fails without it, plus the matching
  the pattern document that owns it (`docs/README.md` maps the numbers; the owning package's pattern file for billing) / README update. Disclose a gap you
  leave open rather than omitting it.
- Commits use `fix:`/`feat:`/`test:`/`docs:`/`infra:`/`chore:` prefixes; the body states the
  failure mode and root cause. Work on a topic branch and open a PR to `main`.
- After opening a PR, report its CI result and don't call the work done while checks are pending
  or red. A hook (`.claude/hooks/ci-watch.sh`) watches CI after every `gh pr create` and wakes you
  with the result, labelling each failure "also red on main" (pre-existing) or "NOT red on main"
  (investigate). Its silence is not proof of green — it fails open — so if no report arrives,
  confirm with `gh pr checks <n>` (`test-live` and `deepeval` take 10+ min).
- Keep changes reviewable: one logical change per PR, aiming for ≤ ~400 hand-written lines with
  ~1,000 as the ceiling (generated, lock and scaffold files don't count). If a task will exceed
  that, propose a split before writing code — Spec Kit's task phases are natural PR boundaries —
  and say so when it genuinely can't be split.
- Files: ~500 lines is a prompt to ask whether a module has two responsibilities, not a hard cap.
  It doesn't apply to test files. Split by responsibility, never mechanically (no `foo_part2.py`).
- Verify claims about third-party behavior against the installed source or a real run — the repo
  has been bitten by plausible-sounding assumptions (LangGraph resume semantics, redis-py
  timeouts, psycopg transactions).

## Don't touch

- `.env`, `.env.prod`, `CREDENTIALS.local.md` — secrets, gitignored, and blocked for Claude by
  `.claude/settings.json`. Never put their contents in output, logs, commits or docs; edit
  `.env.example` instead.
- `requirements-lock.txt` — machine-generated from `requirements.txt`; regenerate, don't hand-edit.
- `checkpoints.sqlite3*`, `.venv/`, `promptfoo/node_modules/`, `.mypy_cache/` — local artifacts.

## Guardrails

`.claude/settings.json` (shared, committed) enforces what prose can't:
- `deny` on reading or editing `.env`, `.env.prod` and `CREDENTIALS.local.md`.
- `ask` before `make clean`, `make clear-*`, `make obs-clean` and `make restart-all` — they delete
  volumes or kill running processes.
- A `PostToolUse` hook (`.claude/hooks/ruff-check.sh`) runs `ruff check` on each Python file right
  after it is edited and feeds violations back immediately. It is the fast loop for CI's `lint`
  gate, not a replacement for it, and it fails open if ruff isn't installed.
- A second `PostToolUse` hook (`.claude/hooks/ci-watch.sh`, async) waits for CI after every
  `gh pr create` and wakes Claude with a pass/fail summary that separates failures already red on
  `main` from new ones. Set `CLAUDE_CI_WATCH=0` to opt out.

Personal overrides go in `.claude/settings.local.json` (gitignored).

## Spec Kit

This repo uses GitHub Spec Kit: skills in `.claude/skills/speckit-*`, templates and the
constitution in `.specify/`. Flow: `/speckit-specify` → `/speckit-plan` → `/speckit-tasks` →
`/speckit-implement`. A plan's Constitution Check must address each principle it touches, and a
feature that adds a write tool must state its capability tier, tenant scoping and idempotency
story. Amend the constitution only through `/speckit-constitution` and a PR.

Path-scoped guidance loads automatically from `.claude/rules/`: `side-effect-tools.md`,
`runtime-reliability.md`, `testing.md`.

`specs/README.md` is the index: closely related specs share a folder (016 is in `specs/015-…`), a spec that moved in keeps its number in its ids (`016-FR-001`), and every folder has the same eight parts (`tests/core/test_specs_layout.py`). A new feature gets its number, its folder or the folder of the feature it continues, and a row there.

The billing package's own specs (010-013) live in `packages/billing/specs/`; `specs/` keeps a one-file pointer for each, so Spec Kit still counts the numbers as taken (014 is the model-serving and evaluation-harness spec, 015 builds on it with label sets on the ML service and tiered model routing, 016 puts that behind a decision interface shaped like the hosted Jev one, 017 is the MCP gateway, 018 is the edge authentication and rate-limit service, 019 is the hexagonal restructuring: ports, adapters and a composition root, 020 puts the CLI and the Telegram channel behind the front door, 021 gives the Telegram channel approvals by button, parallel chats, a webhook and account linking, 022 puts PgBouncer in front of the app's databases and adds Pyroscope profiling, and 023 rewrites the web UI as a React application in `web/`; 024 is distributed tracing with one id shared with Langfuse, and 025 is the runtime contract an agent platform can drive, built one pull request at a time, and 026 is trusted platforms, systems with their own users that the front door registers, 027 is the Paperclip adapter in `integrations/paperclip/`, 028 is autonomous mode, and 029 is connectors, a tenant's own Slack channels for its critical notices, 030 is approving a paused action from Slack (part 2 of 029), 031 is shared team conversations with reader and approver roles (the constitution's 4.0.0), 032 is system runs, a deployment's own pipeline starting an agent turn the team answers (the constitution's 5.0.0), 033 is the team mailbox, a watcher that triages a shared Gmail inbox and starts a system run for what the team must decide, 034 is the mail scenarios, the demo and the team's notices, 035 is turn hints, a stream that tells an open page a turn started so it stops polling, and 036 is `support-public`, the assistant for a deployment's customers, with the `domains` tag on documents and who may open which domain (the constitution's 5.1.0), and 037 is the playbook board that tells the truth, a recorded verdict that gates a playbook's writes, a guard on answers that claim a write that never ran, and scenarios that say which tools a run must call, and 038 is connected apps: a person connects their own Gmail, Google Drive, Sheets, Docs, Calendar, Notion, Slack, X, Facebook Page or Telegram bot and the agent acts through it, built as a self-contained package `packages/connections/` (its docs live there, with a pointer in `specs/`; delivery PRs 1 to 15 so far: the foundation, the Apps pages at `/v1/apps` and `#/apps`, connecting an account (OAuth bound to the browser by a cookie, or a pasted secret), and the agent's tools over the port `app/ports/outbound/connected_apps.py` (`app/domains/shared/app_tools.py`; each write's account is chosen by `agent`, shown on its approval card and checked when it runs), and the connect card in the conversation (`tool_end.connect`), then the five Google apps, run once against the real Google (TOOL_PATTERNS.md 211), Notion, run once against the real one (212), Slack as the person and the Slack bot, run once against the real one (213), and Telegram through a pasted bot token, run once against the real one (214), and a Facebook Page, run once against the real one (219)), and 039 is knowledge pages: uploaded documents read into facts with their source sentence, reviewed by a knowledge editor and published as pages the assistants answer from (the constitution's 5.2.0); the next is 040).
