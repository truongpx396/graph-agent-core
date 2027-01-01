# Graph Agent Core Constitution

## Core Principles

### I. Fail-Closed Tenant Isolation (NON-NEGOTIABLE)
Every read and write MUST be scoped to the caller's tenant (and, for personal data, owner).
- A `SecurityCtx` (`tenant`, `principal`, `claims`) MUST come only from
  `config["configurable"]["ctx"]`, stamped once upstream. It MUST NOT be derived from message
  content, tool arguments, or model output.
- Scoping MUST be enforced inside the store query (`WHERE tenant = %s`, a Qdrant pre-filter via
  `Policy.lower`). A Python post-filter over an unscoped result is forbidden.
- Every tool that touches tenant data MUST independently check ctx (`ctx_or_refuse` /
  `valid_ctx`) and refuse when it is missing or malformed. It MUST NOT rely on an upstream node
  having already checked.
- A child table MUST carry its own `tenant` column rather than inherit it solely via a join.
- Unknown or missing security state MUST resolve to refusal, never to a default tenant.
- A document MAY say which domains it is for (`domains` on its point). A domain's retrieval is then
  narrowed by that tag, in the same store-native pre-filter and never by a post-filter, and the
  narrowing only ever adds to the tenant predicate. A domain built for customers (Principle II)
  reads only documents that list it: an untagged document is the team's, so forgetting to tag
  leaks nothing. A scope that would match nothing MUST be refused where it is made, never lowered
  to a filter that matches everything (specs/036).

Rationale: a buggy post-filter and a correct one look identical until a cross-tenant leak
appears on an untested query; a store-native predicate fails loudly instead.

### II. Mandatory Human Approval for Side Effects (NON-NEGOTIABLE)
Every tool MUST declare `read_only`, `mutating`, or `outward` in its `TOOL_CAPABILITIES`.
- Any non-`read_only` call MUST route through `human_approval` unconditionally. The node MUST ask
  a person, except under autonomous mode below. No other flag, env var, or per-domain setting may
  bypass it.
- **Autonomous mode** (specs/028). `human_approval` MAY approve a batch of calls itself only when
  ALL of the following hold. Anything unknown or missing MUST mean it asks.
  - A person asked for it on the message that opened the turn. It never carries to a later one.
    (A system run, below, has its own condition in place of this one, and no other.)
  - Every non-`read_only` call in the batch is `mutating`, is listed `auto_approvable` by its
    domain in code, and is named by the operator in `AUTO_APPROVE_TOOLS` (empty by default, which
    turns the mode off).
  - The conversation has made no `outward` call. An `outward` call is never approved this way, and
    after one, nothing later in that conversation is.
  - The turn is within `MAX_AUTO_APPROVALS_PER_TURN`.
  - The turn is attended and its person is this deployment's own: not an unattended caller, and not
    a registered platform's user (specs/026).
  - The decision is made once, when the model asks for the calls, and checkpointed with them. A
    waiting approval MUST NOT be answered by a later recomputation.
  - Every call approved this way MUST be marked on the turn's events, so that a client shows it
    while the turn runs, and MUST be logged and counted.
- A tool MAY be listed `auto_approvable` only if what it writes stays inside the deployment, only
  adds (never rewrites or removes), is read back only by a call that asks for it, framed as
  untrusted data, and is never treated as instructions by a later step or job. A write to memory or
  to the knowledge base, and anything that notifies or schedules, never qualifies.
- A tool missing from the capability mapping MUST be treated as `outward` (fail closed).
- Unattended callers (Telegram long-poll, fire-and-forget queue jobs) MUST auto-decline a pause
  via `astream_events_turn_unattended`; they MUST NOT auto-approve. A system run (below) is not an
  unattended caller: it does not decline, and it does not approve either.
- The answer to a pause MUST be a person's. It comes from the conversation's owner, from a person
  who holds an approver role on a shared conversation (below), or from a platform an operator has
  registered at the front door to sign for its own users (specs/026), delivering the answer of the
  user it signed for. Such a platform MUST send an answer only when a person made it and MUST NOT
  answer on its own; where nobody can be asked it is an unattended caller, and the rule above
  applies. No code can check that promise, so: only an operator registers a platform, a
  registration MAY switch approval off, and every answer MUST be logged with the tenant and person.
- **Shared conversations** (specs/031). A conversation is its owner's. Another person of the SAME
  tenant MAY read it, continue it or answer its pauses only when ALL of the following hold.
  Anything unknown or missing MUST mean they may not. This is the only exception to a
  conversation being its owner's, and it never crosses a tenant (Principle I).
  - The operator named the conversation's domain (`SHARED_SESSION_DOMAINS`) and the role
    (`SHARED_SESSION_READER_ROLES`, `SHARED_SESSION_APPROVER_ROLES`), for every shared domain or
    for that one alone. Both are empty by default, which shares nothing, and a domain not named
    stays private to whoever started each conversation.
  - The role comes only from the verified sign-in token: the `roles` claim the front door checks and
    signs into the internal identity. It MUST NOT come from a request header or body, a tool
    argument, a message or model output. A registered platform's user (specs/026), an unattended
    caller and a client in header mode never hold one.
  - The decision is one pure, default-deny function (`app/core/session_access.py`, `decide`) of the
    caller's tenant, person and roles, the conversation's owner and domain, and the operator's
    rules. A person it refuses is answered as for an unknown conversation (the same 404), and
    nothing is read, queued or marked for them.
  - Only an approver answers a pause or cancels a turn. A reader reads.
    `SHARED_SESSION_READERS_CAN_CONTINUE` lets a reader send a message and nothing else: no
    setting lets a reader answer, cancel or delete. Only the owner deletes.
  - What a teammate sends runs as that teammate (their tenant, person and roles), and never changes
    who owns the conversation. An answer by a teammate is no autonomous approval: autonomous mode
    keeps its own rules above.
  - Every answer MUST be logged with the tenant, person, conversation, approval id and its basis
    (owner or approver), and every access a role allowed or refused MUST be counted
    (`agent_session_access_total`).
  - The Slack and Telegram channels stay the owner's own: they carry an approval to its owner and
    to nobody else.
- **System runs** (specs/032). A deployment's own pipeline (a mail watcher) MAY start an agent turn
  with no person asking, only as follows. Anything unknown or missing MUST mean it does not start.
  - It goes through the API and the front door like any caller, so the API stays the only queue
    producer: as a service account of one tenant whose verified token carries a role the operator
    named for system runs (`SYSTEM_RUN_ROLES`), in a domain the operator named
    (`SYSTEM_RUN_DOMAINS`). Both are empty by default, which turns it off. A registered platform's
    user and header mode never can.
  - The turn's first message is built by the server from a closed form: a playbook that exists
    among the domain's own skills, a reference (a cleaned id), and labels from a closed
    vocabulary. Nothing the event's source wrote (a mail's subject or body) is in it: the agent
    reads that through a read-only tool, framed as untrusted data.
  - It is a run, not a decline. A non-`read_only` call PAUSES the run exactly as an attended turn
    does, and the pause is answered only by a person who holds an approver role in that domain
    (shared conversations, above). The service account never answers and never holds an approver
    role. It owns the conversation, which is marked shared when it is created, so the people of
    that domain who hold a role may read it and nobody else.
  - It is bounded: one run per event reference (a redelivered event starts nothing twice), a cap
    on runs per hour and on runs waiting for an answer per tenant, and a pause nobody answers
    within the operator's window is cancelled, never approved.
  - A pause MUST be made known to people: posted to the tenant's team channel, and listed to
    approvers.
  - Autonomous mode applies to a system run only when the operator enabled it for the domain and
    the event asks, and every rule of autonomous mode above still holds (the operator's
    `AUTO_APPROVE_TOOLS`, additive in-house tools, never an `outward` call, none after one). An
    event can only lower autonomy relative to what the operator allowed: nothing it carries can
    raise it. This replaces, for a system run alone, the condition that a person asked for it.
  - Every start MUST be logged with the tenant, service account, domain, playbook, reference and
    thread, and counted.
- **Customer-facing domains** (specs/036). A domain MAY declare its audience `public`: an assistant a
  customer of the deployment talks to, not its staff. Anything unknown or missing MUST mean `staff`.
  Mandatory approval asks the conversation's owner, who here is the customer, so the domain is built
  by exclusion:
  - Its manifest MUST list no `outward` tool (one missing from the capability mapping counts as
    `outward`) and no `auto_approvable` tool, and it MUST read documents only through a `search_docs`
    bound to its own knowledge scope. `build_graph` refuses a manifest that does not. The customer
    approves only what stays in their own scope, as a person submits a form (a ticket of their own, a
    comment on it); nothing that costs the operator or reaches outside is theirs to approve, and
    autonomous mode never applies to them.
  - None of its tools MAY notify, page or post to a team channel: a customer cannot make the
    operator's channel ring.
  - A person MAY open a `public` domain by being signed in to the tenant. A `staff` domain is opened
    only by a person whose verified `roles` claim holds a role the operator named (`STAFF_ROLES`);
    with none named the check is off, so a deployment that lets a customer sign in MUST name it
    first. The role comes only from the verified sign-in token. A domain a person may not open MUST
    be answered as one that does not exist. Header mode and a registered platform's user (specs/026,
    whose domains the front door limits) are not decided here.
  - What it creates for the team (a ticket) MUST be bounded per customer.
- Subagents MUST be restricted to `read_only` tools, enforced at catalog-build time, and MUST
  NOT be able to spawn subagents.
- Cron or other unattended jobs that need a write MUST call the domain's `_impl` functions
  directly as a fixed pipeline. They MUST NOT enter the tool-calling agent loop in their own
  process. The one other thing such a job MAY do is start a system run through the API.

Rationale: a RAG agent is exposed to untrusted content on nearly every turn; write capability
plus untrusted content is one gamble away from a document steering a real write.

### III. Fixed, Typed Tools — Never Generated Operations
A tool is a closed, typed, reviewable operation; the model chooses parameters, never
constructs the operation.
- Every tool MUST declare an explicit Pydantic `args_schema`; free-form fields MUST have
  length and format bounds, and categorical fields MUST be closed enums.
- Queries MUST be parameterized, with fixed SQL text. No tool may expose `execute(sql)`,
  `eval`, or a model-written query or path as a write target.
- A write tool's target identity (row id, Qdrant point id) MUST be derived by code, never
  supplied by the model.
- A broad third-party tool surface (e.g. OpenSandbox's lifecycle API) MUST be wrapped behind a
  small, flat, purpose-built tool set. The raw catalog MUST NOT be handed to the model.
- A model-capability failure MUST be checked first for a structural cause (tool order, schema
  shape, argument passing) before it is "fixed" with more prompt text.

Rationale: the access boundary must live in code a reviewer can read, not in a string the
model writes.

### IV. Exactly-Once Side Effects (NON-NEGOTIABLE)
Every `mutating`/`outward` tool MUST be safe to run twice for the same logical action.
- The tool call MUST be wrapped in `idempotent()` (`app/core/tool_idempotency.py`), keyed by the
  provider-assigned `tool_call_id` obtained via `InjectedToolCallId`.
- The write itself MUST also be idempotent at the target, as the second layer: a nullable
  `tool_call_id UNIQUE` column with `ON CONFLICT DO NOTHING`, or a deterministic id
  (`uuid5` / content-addressed) instead of `uuid4()`.
- An "append" MUST be an inserted row keyed by `tool_call_id`, never a concatenation onto a
  shared TEXT column. Aggregate text at read time (`STRING_AGG`).
- A tool's own soft timeout MUST surface as `MutatingToolTimedOutError` and steer the agent to
  verify via a read-only tool. A timed-out write MUST NOT be retried blindly: the retry
  arrives under a new `tool_call_id` that no id-keyed defense can recognize.
- Automatic retries MUST be limited to exceptions the caller proves mean "the call never
  landed". A bare `except Exception` retry is forbidden.
- Crash recovery MUST continue the checkpointed run (`astream_events_continue_turn`); it MUST
  NOT restart a turn that already ran a mutating/outward call, because a restart re-asks the
  LLM and mints unrecognizable ids.
- Dedup-store failure MUST fail open (log + metric), because it is a defense-in-depth layer
  and not a precondition for a tool to work.

Rationale: this app has needed repeated audit rounds to close duplicate-side-effect gaps, and
each round found a window the previous keying could not see. New write paths MUST state their
duplicate story up front.

### V. Bounded, Observable Failure
No loop, wait, retry, or degradation may be unbounded or silent.
- Every loop and blocking wait MUST have an explicit ceiling (iteration, tool-call fan-out,
  token, cost, repeated-action, per-tool timeout, whole-turn timeout, history size, graph
  recursion limit, `first_event_deadline_seconds`, `MAX_AUTO_RECLAIM_RETRIES`). A wait that can
  only end when a counterparty acts MUST also have a deadline.
- Every dependency-failure path MUST pick its policy deliberately and document it: enrichment
  degrades, a failed LLM call retries, a security check fails closed, a defense-in-depth store
  fails open.
- Every degrade-and-continue path MUST increment a metric (`app/core/metrics.py`, or the metrics
  module of the self-contained package that owns the path). A path that
  can leave a human unaware of committed business state (a failed notification, a degraded
  dedup store, a failed upload) MUST also have a Prometheus alert rule in
  `observability/prometheus/alerts.yml`.
- A deliberate broad `except Exception` MUST carry `# noqa: BLE001 - <reason>`. A silent
  `except: pass` is forbidden except for a justified `# noqa: S110`.
- A multi-step operation that fails part-way MUST compensate for what it already did (release
  the claim, delete the orphaned blob). It MUST NOT abort a whole batch for one item's failure.
- Logs and traces carry metadata only (node, `run_id`, duration, outcome), never message content
  or the state dict. Caller-facing errors MUST use the `ErrorCode` envelope
  (`app/core/errors.py`).

Rationale: the recurring real bugs here were silent hangs, orphans, and failure paths nobody
watched — not crashes.

### VI. Untrusted Content Is Data
Anything not authored by this codebase is data, never instructions.
- Retrieved documents MUST be framed in `<retrieved_document>` delimiters, with the system
  prompt stating once that delimited text is data.
- Tool output MUST pass through credential scrubbing (`app/core/scrubbing.py`) before reaching a
  prompt or trace. Server-side fetches of a user-supplied URL MUST use the shared SSRF guard
  (`app/core/url_safety.py`).
- Input moderation MUST run before any retrieval or LLM spend.
- Cross-session memory MUST be written only by the gated `remember` tool and re-filtered by
  tenant and owner on every read. No code may extract memories from turn text on its own.
- `SYSTEM_PROMPT` MUST remain a ctx-free constant: no tenant, principal, timestamp, or other
  per-request value is interpolated into it (prompt-cache stability).
- Facts about what the model did (which sources it cited, whether it called a tool) MUST be
  computed from the output and the graph state, never taken from the model's self-report.
- **Knowledge pages** (specs/039). A page is standing text that the agents answer from, so:
  - Nothing a model read or proposed is on a published page until a knowledge editor
    (`KNOWLEDGE_EDITOR_ROLES`) accepted it and published the page.
  - Every line MUST carry either its document's own words, copied by code from the document and
    never written by a model, or the name of the person who stated it.
  - An assistant's own answer MUST NOT be a source. A draft from a conversation is made only
    when a person asks for it, and only from what people wrote in it.
  - A page is read by exactly the people its documents answer: the same tenant and the same
    domain tags. It never holds a fact taken from someone's memory, and never becomes one.
  - No document is read for pages until the operator names its domain
    (`KNOWLEDGE_PAGE_DOMAINS`, empty by default).
  - A line whose document changed or was deleted leaves the page at once. Taking a line away
    needs no approval; putting one there always does.

Rationale: a poisoned document affects one answer; a poisoned memory replays on every later
turn until removed. A wrong line on a page is worse than either: it is quoted to everyone, as
the company's own word.

### VII. Test Discipline With Real Backends Where They Matter
Behavior is proven at the cheapest tier that can actually prove it.
- The default suite (`make test`) MUST be hermetic: a fake LLM and no live Postgres, Redis,
  Qdrant, or ml-service. Its outcome MUST NOT depend on which containers happen to be running on
  the machine. A new live-service call on the turn path MUST come with an autouse mock in
  `tests/conftest.py`.
- A bug fix MUST land with a regression test that fails without the fix.
- Tests needing a real service MUST carry the matching marker (`integration`, `llm`, `e2e`,
  `deepeval`, `crawl`, `sandbox`) and MUST self-skip, never fail, when Docker or the model is
  unreachable. The default `-m` selection in `pyproject.toml` MUST keep a bare `pytest -q` fast.
- A mock proves statement shape, not database or broker behavior. Code that depends on a real
  `UNIQUE` / `ON CONFLICT` constraint, consumer-group semantics, or checkpointer behavior MUST
  have its reliance on that behavior stated in a comment, and SHOULD gain an `integration`-tier
  test. Today the store tests (`tests/domains/*/test_store.py`) use fake cursors and assert the
  SQL text only; that gap is known and is not to be described as proven.
- A prompt, model-alias, or retrieval change MUST pass `make promptfoo` and the golden-dataset
  `make eval` before release. LLM-judged signals (deepeval, garak, promptfoo-redteam) are
  advisory and MUST NOT be promoted to a hard gate while the judge model is unreliable.
- Claims about third-party behavior (a library's locking, a framework's resume semantics) MUST
  be verified against the installed source or a real run, not assumed.

Rationale: every tier exists because a lower one missed a real bug; the hermetic tier stays
fast only if nothing in it can quietly reach a live service.

### VIII. Why-First Documentation and Honest Gaps
Documentation records why, and the failure that motivated the code.
- A new architectural pattern MUST be added as a numbered entry that states the bug or gotcha
  behind it, to the file that matches its subject: `GRAPH_PATTERNS.md` when it concerns the graph
  (nodes, routing, tools, retrieval, memory, safety, the runtime); `COST_GOVERNANCE.md` when it
  concerns the agent's own spend meter and limits (pricing, usage events, the dollar caps, holds,
  retention); `ENGINEERING_PATTERNS.md` when it is a lesson about this repository's settings or
  tests rather than about the agent; or the pattern file of the self-contained package it belongs
  to (`packages/billing/docs/PATTERNS.md`), or of that package's integration package (see
  "Self-contained packages"). `GRAPH_PATTERNS.md` stays about the graph: a pattern that moves out
  leaves its number in a pointer there (one line or one table row), and a pattern number is never
  reused or shifted. A change that closes a gap MUST update the matching "Extending Further" entry
  in the file that holds the pattern.
- Known limitations MUST be disclosed in the README "Roadmap" or "Extending Further", never
  omitted or papered over. A fix that deliberately leaves an adjacent gap open MUST name it.
- Module docstrings and non-obvious comments MUST explain the invariant and the reason, not
  restate the code. Long-form comments are intentional; the lint config deliberately sets no
  line-length rule.
- A DB invariant that is true but invisible (e.g. `get_connection()`'s `async with` is a
  transaction) MUST be written down where the next editor will read it.

Rationale: this repo is also a teaching reference; a pattern without its motivating failure
cannot be judged or safely changed later.

## Architecture & Technology Constraints

- **Runtime**: Python 3.13 (Dockerfile and CI) for the app. A deployable program in another language is allowed only under
  "Non-Python services" below, and browser code only under "Web client". Tool, store, and client I/O is async-first. The
  durable checkpointer (`AsyncPostgresSaver`) MUST be opened on the same event loop that uses it.
  `MemorySaver` is for tests and ephemeral subagent runs only.
- **LLM access**: every chat and embedding call goes through the LiteLLM proxy
  (`OPENAI_API_BASE`) using model aliases (`chat`, `embed`), never a provider model name. The core
  MUST run fully offline against local Ollama. Cloud use for evaluation and red-team grading
  roles is unchanged. A turn MAY be served by one of TWO optional, operator-configured routed
  aliases (`MEDIUM_CHAT_MODEL` and `STRONG_CHAT_MODEL`, by convention `chat-medium` and
  `chat-strong`). Each is off unless an operator sets it and is never a dependency: with it unset
  or unreachable the core MUST run on the local model, and a failure of it MUST degrade to the
  local model. The routing decision is advisory only and MUST NOT change a tool's capability
  tier, human approval, tenant scoping, idempotency or moderation (Principles I, II, IV and VI).
  A routed alias's shipped default MUST be no more external than `chat` (a larger local model in
  the local stack, the `chat` model itself in production).
- **Stores**: Postgres (`appdata`, plus a dedicated checkpointer database), Qdrant (hybrid
  dense + BM25 retrieval, with the cross-encoder rerank layered on top), Redis (Streams queues,
  semantic cache), MinIO (uploads).
  Appdata access goes through `app/core/sql_store.py`'s pooled `get_connection()`; the only
  other direct psycopg users are the checkpointer pool (`app/agent/runtime/core.py`) and the health
  probe (`app/adapters/inbound/api/health.py`). A self-contained package opens no pool of its own: it receives that
  connection by injection from the host (`credit_billing.db.configure`) and refuses (fails
  closed) when none was supplied.
- **Schema changes**: add a new numbered `postgres-init/NN-*.sql` that continues the sequence.
  Prefer a new script over editing an applied one. State in the script's header how an existing
  volume applies it (init scripts only auto-run on a fresh volume).
- **Checkpoint compatibility**: a `State` or graph-topology change that is not backward
  compatible MUST bump `STATE_SCHEMA_VERSION` (`app/agent/graph/core.py`); a differing build SHA
  alone is not a break.
- **Composition**: a new use case is an `AgentManifest` + `DomainPlugin` under
  `app/domains/<name>/` (`store.py`, `tools.py`, `domain.py`, and `ports.py` for its repository
  port). It MUST NOT fork or branch `build_graph()`. A domain's `allowed_tools` is its sandbox
  boundary; skills and subagents live in the domain's own `skills/` and `subagents/` folders
  (the folder is the owner; a `domains:` tag is refused), so they never leak across domains.
- **Queueing**: the HTTP chat path is the Redis Streams queue; domain is inferred from the
  stream a job landed on, never from its payload. A queue consumer is at-least-once, so its
  handler MUST be safe under redelivery (Principle IV).
- **Configuration**: tunables live in `app/core/config.py` `Settings` (pydantic-settings, read
  from `.env`) with a matching `.env.example` entry. A self-contained package may define its own
  settings class (e.g. `credit_billing.settings.BillingSettings`) that `Settings` inherits, so
  each variable is defined once and keeps its name and its `.env.example` entry. Secrets (`.env`,
  `CREDENTIALS.local.md`) MUST NOT be committed or echoed into logs, traces, or docs.
- **Dependencies**: `requirements.txt` is the human-edited source and every non-obvious pin
  carries a reason comment; `requirements-lock.txt` is machine-generated and is what Docker and
  CI install; dev-only tools live in `requirements-dev.txt`.
- **Observability**: structlog JSON logs correlated by `run_id`; metrics via
  `app/core/metrics.py` pushed over OTLP with explicit histogram buckets (a self-contained package
  defines its own counters on the OpenTelemetry API in its own module, e.g.
  `credit_billing.metrics`, and never imports the host's; the host process still installs the SDK
  and the exporter); Langfuse tracing keyed by `thread_id`. Every node is wrapped by
  `_instrumented` at registration time in `build_graph`, never inside the node body.
- **Self-contained packages**: a module built to be extracted from this repository (today
  `packages/billing/`, imported as `credit_billing`, reached by the app through
  `app/billing_integration/`) follows these rules.
  - It imports only itself and third-party libraries, never the host (`app.agent`, `app.core`,
    `app.adapters.inbound.api`, and so on). The host reaches it only through one integration package, and what the
    package needs from the host arrives by injection (its connection) or is defined in it (its
    settings, its metrics).
  - The boundary is enforced in both directions by a test that fails the build, not by convention
    (`tests/billing/test_billing_core_boundary.py` for the app's side,
    `packages/billing/tests/test_boundary.py` for the package's); a package is not self-contained
    until such a test exists.
  - Principles I, II and IV apply to it unchanged: tenant scoping inside its own queries, no
    module that defines or serves a tool may import it or its integration package, and its
    writes are idempotent at the target.
- **Non-Python services**: a deployable program in a language other than Python (today `services/authlimit/`, Go) follows
  these rules.
  - It lives in its own directory `services/<name>/` with its own module manifest and lock file, its own tests, its own
    Dockerfile and its own CI job. The Dockerfile has a build stage and a minimal runtime stage, both pinned by digest; what
    ships runs as a non-root user and carries no shell or package manager.
  - It imports nothing from the app and the app imports nothing from it. They meet only over an HTTP contract documented
    under `specs/<n>/contracts/`. The only files both sides read are declared (shared test vectors, JSON registries) and are
    read by tests, never by the other side's runtime code.
  - The boundary is enforced in both directions by a test that fails the build (today
    `tests/core/test_authlimit_boundary.py`), not by convention.
  - Principles I, V, VI and VII apply to it unchanged: tenant identity comes only from a verified token; every dependency
    failure has a stated policy, a metric and, where a person could be unaware, an alert (its metric names live in one file
    the alert-drift test reads); a token, key or claim value other than tenant and principal ids never reaches a log, metric
    label or error body; its default test suite is hermetic.
  - Where it implements a rule the Python side also implements (token verification), both implementations are held to the
    same cases by shared vectors that both run, so they cannot drift.
  - Its secrets (signing keys) are mounted at run time from outside the repository; they are never baked into an image or
    committed.
  - A further language or service needs its own Complexity Tracking entry in its plan.
- **Web client**: the browser UI (`web/`, TypeScript, built to static files) follows these rules.
  - It lives in `web/` with its own `package.json` and lock file, its own tests and its own CI job. A dependency release is
    taken once it is two weeks old.
  - It imports nothing from the app and the app imports nothing from it. They meet only over the HTTP API: its types are
    generated from `openapi.json`, and CI fails while they are stale.
  - It decides nothing about identity, tenancy, authorization, approval or limits (Principles I and II): the server does.
    It sends an approval only after a person's action, never on its own.
  - A control that makes a turn less strict (autonomous mode) is off until the person turns it on,
    is not remembered after the page is reloaded or another conversation is opened, and shows on each
    message it was used for.
  - Model output and retrieved text are data (Principle VI): no raw HTML is rendered from them, and nothing in them makes
    the browser request anything without a click.
  - It loads no script or asset from a third party at run time, and keeps an access token only in `sessionStorage`.
  - Its module boundaries are held by a test that fails the build, and its default tests are hermetic (Principle VII).

## Development Workflow & Quality Gates

- **Branches and PRs**: work on a topic branch (`fix/…`, `feat/…`) off `main` and merge via pull
  request. Commit subjects use a conventional prefix (`fix:`, `feat:`, `test:`, `docs:`,
  `infra:`). The body states the failure mode, the root cause, and anything deliberately left
  undone.
- **Required before a PR**: `make lint` (ruff, with the rules `[tool.ruff.lint]` selects in
  `pyproject.toml`), `make typecheck` (mypy, over the directories and at the strictness
  `[tool.mypy]` sets there), and `make test` MUST pass; CI runs the same commands. A lint rule
  or mypy flag MUST NOT be removed or loosened without a PR that states why. Run
  `make test-integration` (Docker) for changes to stores, queues, workers, or SQL.
- **Type-ignore and noqa**: `# type: ignore[code]` and `# noqa: <code>` MUST carry a reason
  comment at the site.
- **Security gates**: trivy, semgrep, and checkov findings are fixed or explicitly justified in
  the relevant config, never silenced without a stated reason. `make eval`, `make garak`,
  `make deepeval`, and `make promptfoo-redteam` are deliberate, manual, or non-blocking by design
  (see Principle VII).
- **Spec Kit gates**: a plan's Constitution Check MUST address each principle the feature
  touches. A feature that adds a `mutating`/`outward` tool MUST state, in its spec or plan, the
  tool's capability tier, its tenant scoping, and its duplicate-side-effect (idempotency)
  story. A feature that adds a store or queue consumer MUST state its failure policy and the
  metric/alert covering it.
- **Definition of done**: a behavior change ships with tests at the right tier, the matching
  `GRAPH_PATTERNS.md` (or the owning package's pattern file) / README updates (Principle VIII),
  and, where a degrade path was added, its metric and alert rule (Principle V).

## Governance

This constitution supersedes ad-hoc practice and individual preference. When it conflicts with
a description in `GRAPH_PATTERNS.md`, a package's pattern file or the README, the constitution
states the intent and the conflicting document MUST be corrected.

- **Amendments**: change this file in a pull request that states the rationale, the Sync Impact
  Report, and, for any rule that existing code violates, a migration plan listing the violating
  sites. Principles I, II, and IV are NON-NEGOTIABLE: weakening one requires a MAJOR version
  and explicit maintainer sign-off in the PR.
- **Versioning**: semantic. MAJOR for a removed or redefined principle or a weakened
  NON-NEGOTIABLE rule; MINOR for a new principle or section or materially expanded guidance;
  PATCH for wording and clarifications.
- **Compliance review**: every PR description and review MUST confirm the change against the
  principles it touches. A violation that cannot be avoided MUST be recorded and justified in
  the plan's Complexity Tracking table, not merged silently. Complexity beyond what a principle
  requires MUST be justified.
- **Runtime guidance**: day-to-day development guidance for agents and contributors lives in
  `CLAUDE.md` and `.claude/rules/`; those files MUST NOT contradict this constitution.

**Version**: 5.2.0 | **Ratified**: 2026-10-01 | **Last Amended**: 2026-12-31
