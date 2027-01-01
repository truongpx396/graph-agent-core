"""Typed, validated settings via Pydantic (pydantic-settings).

Values are read from the environment / .env. A single `Settings` instance is
created and its fields are also re-exported as module constants so existing
imports (`from app.core.config import QDRANT_URL`) keep working.
"""
import re
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import Field, field_validator, model_validator
from pydantic_settings import SettingsConfigDict

from app.core.routing_policy import DEFAULT_LONG_PROMPT_CHARS

# The connected apps package's settings (specs/038), inherited the same way: defined once in the package with their checks, read by the package
# through `connected_apps.configure(settings=...)` (app/connections_integration). Nothing else in the app reads them.
from connected_apps.settings import ConnectedAppsSettings

# The billing package's own settings (specs/011-billing-module-boundary, specs/013-billing-owns-the-meter): every billing variable (providers,
# webhooks, credentials, the rate, the gate, the export, the wallet reconciliation) is defined in the package, with its validators. `Settings`
# inherits the class, so the environment variables, defaults and bounds are exactly what they were. The agent app itself reads only the webhook
# route's rate limit from here (a host middleware, `app/adapters/inbound/api/rate_limit.py`); everything else billing is read by the package.
# `X as X` is the explicit re-export (what mypy's no_implicit_reexport asks for): the host's webhook rate-limit middleware reads the limit from here.
from credit_billing.settings import (
    BILLING_WEBHOOK_RATE_LIMIT_PER_MINUTE as BILLING_WEBHOOK_RATE_LIMIT_PER_MINUTE,
)
from credit_billing.settings import (
    BillingSettings,
)

# Also load .env into os.environ so third-party SDKs that read env vars
# directly (e.g. the Langfuse client) pick up their keys.
load_dotenv()


# A window something still reads must never lose spend: a monthly cap reads back 31 days, the reconciliation up to 35, the export
# outbox gives up on an unsent event at 30. Retention below this would let the sweep delete spend that is still inside one
# (app/agent/cost/usage_events_retention.py::sweep_old_events).
USAGE_EVENT_MIN_RETENTION_DAYS = 35

# How long a conversation's lock (`agent:lock:<thread>`) lives without being renewed. The worker holding it renews it every third of this while the job
# runs (`agent_worker.py`), so it does not have to outlast the longest turn: it only bounds how long a CRASHED worker's lock keeps the conversation
# busy. A constant, not a setting: `agent_worker_reclaim_idle_seconds` must exceed it, so a reclaimed job never meets the dead worker's live lock
# (`Settings._the_queue_timings_stay_in_order`; PRODUCTION_REVIEW.md R05).
THREAD_LOCK_TTL_SECONDS = 60


class Settings(BillingSettings, ConnectedAppsSettings):
    # `hide_input_in_errors`: a ValidationError normally prints the offending raw value (`input_value='...'`). This class
    # holds API keys and webhook signing secrets (the billing ones are inherited from BillingSettings, which sets the same
    # option), and a settings error is printed at import time, to a terminal or a container log, so a key pasted into the
    # wrong variable (or a malformed BILLING_WEBHOOK_SECRETS) would be echoed whole. The error still names the field and
    # the rule; it just no longer repeats the value.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # LLM proxy (OpenAI-compatible LiteLLM endpoint)
    openai_api_base: str = "http://localhost:4000/v1"
    openai_api_key: str = "sk-anything"
    chat_model: str = "chat"
    embed_model: str = "embed"
    # How the embedding model must be fed (specs/014 FR-016). nomic-embed-text-v1.5's card says its input "must include a task
    # instruction prefix" (`search_query: ` for a question, `search_document: ` for a stored passage); until these settings existed the
    # app sent the same raw text for both, because one function (`embed_text`) served both roles. Both default to EMPTY so behavior is
    # unchanged: a prefix changes the embedding space even though the model does not, so turning one on needs `make reembed` for every
    # collection, which the embedding identity (app/adapters/outbound/embeddings/embedding_identity.py) makes impossible to forget. The A/B that says whether
    # it is worth it is `make model-eval` (specs/014 User Story 1), not an assumption.
    embed_query_prefix: str = ""
    embed_document_prefix: str = ""
    # An operator label folded into the embedding identity. The alias resolver (app/adapters/outbound/litellm/model_catalog.py) sees which model an alias
    # points at, but not that the same name was re-pulled to different weights in place (an Ollama tag moved); bump this when that
    # happens so the identity changes and the guard demands a re-embed.
    embed_model_revision: str = ""
    # How long a collection's embedding identity check is cached, so a search costs no extra round trip. A re-embed's alias swap is
    # picked up by every process within this long.
    embed_identity_cache_seconds: float = 10.0
    # How long the gateway's answer to "which model is behind this alias" is trusted. It was once kept for the process life, so re-pointing the
    # `embed` alias without restarting the app went unnoticed and one model's queries searched another's vectors (pattern 67).
    model_resolve_ttl_seconds: float = 60.0

    # Qdrant
    qdrant_url: str = "http://localhost:6333"
    collection: str = "docs"

    # Multi-tenant isolation (app/core/security.py) — the tenant scripts/tools/seed.py
    # stamps on seeded sample docs, so `make ingest` has a tenant without a
    # signup flow. A real deployment ingests per real tenant.
    default_tenant: str = "ecorp"

    # Langfuse
    langfuse_host: str = "http://localhost:3000"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    # Where a BROWSER reaches Langfuse (`langfuse_host` is where this process does: a container's name for it is no address a person can open). With it, a system run's
    # start card links to its trace (`/trace/<id>` redirects to the project); empty shows the trace id only (specs/034, Part 8).
    langfuse_public_url: str = ""
    # How long process exit waits for the tracing client to flush its queue (app/core/llm_tracing.py). The flush joins the
    # queue, which retries a batch it cannot deliver, so with Langfuse unreachable it took about 90 seconds: longer than
    # a container is given to stop, so the worker was killed instead of exiting. Past this the flush is abandoned.
    langfuse_shutdown_timeout_seconds: float = 5.0

    # Durable checkpointer (app/agent/runtime/core.py) — survives a process restart.
    # Separate DB from the shared Postgres stack (own schema/lifecycle via
    # AsyncPostgresSaver.setup()); Postgres not SQLite because it's shared
    # across multiple processes (API + agent_worker.py replicas). Tests
    # degrade gracefully when unreachable (see test_durable_checkpoint.py).
    checkpointer_database_url: str = "postgresql://langfuse:langfuse@localhost:5432/checkpointer"

    # Hybrid retrieval (app/adapters/outbound/embeddings/embeddings.py, qdrant_store.py) — sparse
    # (BM25) + dense, fused server-side, then cross-encoder reranked. See
    # GRAPH_PATTERNS.md pattern 20.
    #
    # Sparse (BM25) runs locally via fastembed/ONNX — lexical scoring, no
    # serving-infra question, cached after first download.
    sparse_model: str = "Qdrant/bm25"
    # Reranking is a real ONNX cross-encoder and was a measured concurrency
    # bottleneck in-process (each call held a thread-pool slot plus ONNX's
    # own all-cores default under a 50-concurrent-turn burst). Moved to a
    # dedicated container (deploy/dev/app.yml's `ml-service`,
    # services/ml-service/main.py) to get it off agent-worker's GIL entirely.
    #
    # Hand-rolled FastAPI + onnxruntime, not TEI — TEI was tried
    # (BAAI/bge-reranker-base) and measured against this workload first:
    # ~94% rejected under a 100-simultaneous burst, ~84s to sustain 100
    # requests, 2.26GiB idle. This service handles that burst with zero
    # rejections, ~14s sustainably, ~200-420MiB. Also hosts a second ONNX
    # model (Llama Prompt Guard 2, app/core/moderation.py's ML injection layer) in
    # the same container, hence the generic name — see
    # services/ml-service/main.py for full reasoning and measured numbers.
    ml_service_url: str = "http://localhost:8083"

    # Model routing (specs/014, specs/015, GRAPH_PATTERNS pattern 68). OFF by default and inert: with `router_mode` "off" nothing is asked of the classifier
    # and every call is byte-identical to a build without this feature. "shadow" decides, counts and logs every turn's tier but runs the turn on the
    # local model, so an operator reads what the router WOULD have spent before it spends anything; "on" acts. The tiers are gateway ALIASES
    # (`chat-medium`, `chat-strong` in deploy/{dev,prod}/litellm-config.yaml), never a provider's model id; an empty alias means that tier does not exist and a decision for it
    # steps down to the next tier below. One operator-wide ceiling and switch: per-tenant control is a deliberate gap (the spec's "Not built").
    router_mode: Literal["off", "shadow", "on"] = "off"
    medium_chat_model: str = ""
    strong_chat_model: str = ""
    router_max_tier: Literal["local", "medium", "strong"] = "strong"
    # Whether the router asks the ML service for the topic of the message (POST /v1/decide, the `route-topics` question); false means rules only.
    router_labels: bool = True
    # The `long_prompt` rule fires at this many characters. Not below 200: a rule that fires on an ordinary question is a router that always escalates.
    router_long_prompt_chars: int = Field(default=DEFAULT_LONG_PROMPT_CHARS, ge=200)
    # The label call's deadline. A miss leaves the rules to decide, so this bounds what routing can add to a turn (the service's own deadline is
    # shorter; this is the backstop). Capped so a typo cannot make routing slower than a turn.
    router_timeout_seconds: float = Field(default=1.5, gt=0.0, le=5.0)

    @model_validator(mode="after")
    def _the_router_is_configured_to_do_something_it_can(self) -> "Settings":
        # Messages name the variables, never their values: a settings error is printed at import time to a terminal or a container log.
        aliases = {"CHAT_MODEL": self.chat_model, "MEDIUM_CHAT_MODEL": self.medium_chat_model, "STRONG_CHAT_MODEL": self.strong_chat_model}
        named = [(name, alias) for name, alias in aliases.items() if alias]
        if len({alias for _name, alias in named}) != len(named):
            raise ValueError(
                "CHAT_MODEL, MEDIUM_CHAT_MODEL and STRONG_CHAT_MODEL must name three different gateway aliases (or leave the last two empty): "
                "a router that can only pick the same model is a misconfiguration"
            )
        if self.router_mode != "off" and not (self.medium_chat_model or self.strong_chat_model):
            raise ValueError(
                "ROUTER_MODE=shadow|on needs MEDIUM_CHAT_MODEL or STRONG_CHAT_MODEL (a gateway alias to route to, e.g. chat-strong); "
                "refusing to start rather than run a router that can never route anywhere"
            )
        return self

    hybrid_prefetch_limit: int = 20  # candidates pulled per leg (dense, sparse) before fusion
    rerank_top_k: int = 5            # final results returned after rerank

    # Where the bundled skills and subagents live: <domains_dir>/<domain|shared>/{skills,subagents}/<name>/. Disk is
    # truth for a skill's body (use_skill) and a subagent's prompt; relative to the working directory, shipped in the image.
    domains_dir: str = "app/domains"

    # Skill packages (app/agent/tools/skill_catalog.py, pattern 45) — bundled SKILL.md
    # files, a *procedural capability* shipped with the app, not tenant data.
    # `skills_collection` is a SEPARATE Qdrant collection (never `collection`
    # above) holding {name, description} for skill_search, rebuilt via
    # `make index-skills`.
    skills_collection: str = "skills"
    # 1, not a more generous top-K: live-verified (tests/live/
    # test_chat_ui.py::test_a_skill_is_found_and_followed, qwen2.5:3b, this
    # app's own real default) that even ONE distractor candidate alongside
    # the genuinely correct match is enough to make this small a model
    # hedge into "none of these are suitable" instead of committing to it
    # — k=2 reproduced the exact same failure as k=3; only k=1 (no
    # alternatives shown at all) passed reliably. Trades away a second
    # chance to correct an imperfect top-1 ranking for a small model that
    # commits confidently instead of second-guessing a right answer.
    skills_search_top_k: int = 1

    # Subagents (app/agent/tools/subagent_catalog.py, pattern 46) — bundled AGENT.md files,
    # each a scoped nested agent run `run_subagent` can delegate to. No Qdrant collection:
    # a subagent's description is embedded in run_subagent's own tool schema.

    # Structured-data tool (app/platform/sql_store.py) — a SEPARATE database in
    # the same Postgres as LiteLLM/Langfuse, not sharing their schema.
    appdata_database_url: str = "postgresql://langfuse:langfuse@localhost:5432/appdata"

    # Semantic cache (app/adapters/outbound/redis/semantic_cache.py) — Redis Stack
    # (RediSearch, for vector KNN), not plain Redis.
    redis_url: str = "redis://localhost:6379"
    # Where the answer cache lives, when it is not the same Redis as everything else. Empty means `redis_url` (development and every deployment that predates this setting
    # are unchanged). The production stack points it at its own Redis (`redis-cache`) because a cache wants `allkeys-lru` and the work queue, the conversation locks and the
    # front door's revocation list must never be evicted: no one eviction policy is right for both (PRODUCTION_REVIEW.md R15).
    semantic_cache_redis_url: str = ""
    semantic_cache_similarity_threshold: float = 0.95  # cosine; a query must
    # be nearly identical in meaning to reuse a cached answer, not just topically close
    semantic_cache_ttl_seconds: int = 3600
    # Whether the answer cache is consulted and written at all (the two nodes stay in the graph either way, so the topology does not depend on it). A
    # conversation's FIRST question is looked up among everything that person asked in the last hour; a later one only among what was cached in its own thread
    # (below). Each lookup adds an embedding and a vector search to a turn and each finished turn an embedding and a write, so turn it off when
    # hit / (hit + miss) of `agent_semantic_cache_total` is small (PRODUCTION_REVIEW.md R33). A turn skipped by rule is `agent_semantic_cache_skipped_total`, not a miss.
    semantic_cache_enabled: bool = True
    # Whether a question AFTER the first uses the cache, inside its own thread only. "yes" or "and for March?" means nothing on its own, so a lookup across
    # conversations matched whatever similar short message was cached elsewhere (R33): a later question is looked up and stored only within its thread, and
    # only when it is long enough, does not point back at the conversation, and what is stored was grounded (graph/cache.py). It adds an embedding and a
    # search to every later turn; `agent_semantic_cache_total{scope="thread"}` says whether that pays, and false returns to first-question-only.
    semantic_cache_threads_enabled: bool = True
    # A later question shorter than this many characters never uses the cache, in either direction: "yes", "do it" and "and for March?" repeat verbatim at
    # different points of one thread and each means something else there. 25 keeps "What is the refund policy?" (26) and drops "more detail please" (18).
    # Characters, not words, so it holds for languages written without spaces; it does not apply to a conversation's first question.
    semantic_cache_min_question_chars: int = Field(default=25, ge=0)

    # Whether any domain suggests follow-up questions after a cited answer (a manifest's `suggest_followups` is the per-domain switch; this is the
    # operator's, for every domain at once, with no code change). `build_graph` reads it when the graph is built, once per process (R30).
    followups_enabled: bool = True
    # How many of yesterday's conversations `scripts/jobs/answer_sample.py` reads and checks (PRODUCTION_REVIEW.md R28), and, if set, from which tenants only (comma-separated).
    # The job reads the FINAL ANSWER and its citations of each sampled conversation, across tenants, and emits counts: it logs and stores no text. A deployment whose data
    # policy does not allow an operator job to read answers leaves the job unscheduled, or names the tenants that agree.
    answer_sample_size: int = Field(default=50, ge=1, le=1000)
    answer_sample_tenants: str = ""

    # An earlier turn's tool result longer than this many characters reaches the chat model as a short note, in the copy it is SENT only: the stored
    # conversation and its checkpoint keep the full text (`messages.without_stale_tool_results`). 0 turns it off. 2,000 characters is a few paragraphs.
    # The provider's prompt cache sees the prefix change once, when a new turn starts; within a turn it is stable (PRODUCTION_REVIEW.md R31).
    stale_tool_result_max_chars: int = Field(default=2000, ge=0)

    # Output checks (graph/output_checks.py) that do NOT run when a turn was routed to the `medium` or `strong` tier (the router, pattern 68), as comma-
    # separated codes. Many checks exist to correct a 3B or 7B local model, and a false positive costs another full model round. Empty by default: nothing
    # changes until an operator has read `agent_output_check_fired_total{check, tier}` and chosen. `build_graph` refuses an unknown code, and `leaked_prompt`
    # and `fabricated`, which protect the person and apply to every tier. The local tier is never affected (PRODUCTION_REVIEW.md R32).
    output_checks_off_on_routed_tiers: str = ""
    # An answer that opens by saying the pre-fetched documents lack it is asked once more without them, so the model can use a tool; the first answer comes
    # back if it uses none (GRAPH_PATTERNS.md pattern 105). One extra model call on those turns, and their first sentence is held back while it is judged.
    context_gap_reask_enabled: bool = True

    # Autonomous mode (GRAPH_PATTERNS.md pattern 134, specs/028): the tools, comma-separated, that a turn a person asked to run autonomously may
    # use without an approval. Only a tool its domain also lists as `auto_approvable` counts. Empty, the default, turns the mode off.
    auto_approve_tools: str = ""
    # The most writes one turn may approve that way; the next one asks.
    max_auto_approvals_per_turn: int = Field(default=3, ge=1, le=20)

    # Cross-session memory retention (app/core/security.py, app/adapters/outbound/qdrant/memory.py)
    # — a memory older than this is invisible at RECALL time (Policy.lower),
    # not just eventually removed by delete_memories (pattern 33).
    memory_retention_days: int = 365

    # Send every tool to the chat model as a strict-mode schema (app/core/tool_schema.py). A provider that supports OpenAI's
    # "strict" function calling then decodes the arguments against it (only real enum values, only declared fields). The local
    # Ollama path does not: LiteLLM hands `tools` to it untouched and it ignores the key, so there strict buys nothing and
    # costs something. It lists every argument as required (an optional one as nullable), and the smallest model CI runs
    # (`qwen2.5:1.5b`) answered 9 of the probe's 19 tool prompts with it against 12 without (`qwen2.5:7b`, which `chat` is: 19 and
    # 19). So it is OFF until the chat alias points at a provider that enforces it; turn it on together with that change
    # (pattern 74). The tools' own validation is the same either way.
    tool_calls_strict: bool = False

    # Conversation history, in estimated tokens (graph/context_tokens.py, pattern 13). Past the ceiling the oldest turns are summarized until at most
    # the floor is left. The window is what the web client's context meter counts as 100%. A model with a smaller window than the ceiling cannot
    # hold such a conversation: lower all three for one (the dev gateway's opt-in local model holds 32,000).
    context_window_tokens: int = Field(default=300_000, gt=0)
    history_token_ceiling: int = Field(default=250_000, gt=0)
    history_token_floor: int = Field(default=10_000, gt=0)

    # Tokens one turn may ADD before its next tool call is refused (graph/routing.py): its replies and what its tools bring back. The history re-sent
    # on every call is not counted (graph/context_tokens.py::tokens_against_budget), or a conversation longer than this could use no tool. What
    # re-sending costs is bounded by the dollar ceiling below and a loop by MAX_ITERATIONS (graph/state.py). A nested run counts everything.
    max_tokens_per_turn: int = Field(default=100_000, gt=0)

    # Per-run cost ceiling (graph/routing.py::graph_edge_route_after_agent, pattern 35) —
    # a HARD stop before the next tool/LLM call, independent of
    # MAX_TOKENS_PER_TURN (a token cap bounds work; a dollar cap bounds what
    # that work costs on the configured model tier). $0 for local Ollama
    # models, so it only starts mattering once OPENAI_API_BASE points at a
    # real paid provider. 2.00 lets a turn at full history (250,000 tokens
    # re-sent on each call) make every one of MAX_ITERATIONS calls on the
    # default and medium tiers, and about six on the strong one, at the dev
    # shadow prices. It is also what each running turn HOLDS against its
    # tenant's daily cap and credit balance (cost/budget_holds.py): at $200 a
    # day, about a hundred turns of one tenant can run at once.
    max_cost_usd_per_turn: float = 2.00

    # Per-run cost ceiling for a NESTED subagent run (app/agent/tools/run_subagent.py::run_subagent_impl,
    # pattern 46) — smaller than max_cost_usd_per_turn above. A subagent's
    # spend is recorded to the ledger for audit but NOT folded back into the
    # parent turn's live total_cost_usd (disclosed gap, pattern 46), so this
    # is the only real enforcement on one subagent call's spend.
    max_subagent_cost_usd_per_run: float = 0.15

    # Per-tenant ceiling across MANY turns (app/agent/runtime/core.py's
    # budgets.check_tenant_daily), rolling 24h window against the usage events —
    # distinct from MAX_COST_USD_PER_TURN, which only sees one turn at a
    # time. Same "$0 on local Ollama" note applies.
    max_cost_usd_per_tenant_per_day: float = 200.0

    # The other three spend limits (app/agent/cost/budgets.py). All are OFF at 0, so a deployment that
    # sets none of them behaves exactly as before and pays for none of their ledger reads.
    # `month` is the CALENDAR month in UTC (resets on the 1st, like an invoice); `day` is the
    # rolling 24h above. A person's limit applies to that person's spend inside their tenant,
    # and is checked after the tenant's: an organisation-wide stop is reported first. A person
    # who runs several conversations at once can overshoot their own limit by up to
    # (concurrent turns) x MAX_COST_USD_PER_TURN — in-flight holds are per tenant, not per
    # person — so these are soft guard rails; the tenant limits are the exact ones.
    max_cost_usd_per_tenant_per_month: float = Field(default=0.0, ge=0)
    max_cost_usd_per_principal_per_day: float = Field(default=0.0, ge=0)
    max_cost_usd_per_principal_per_month: float = Field(default=0.0, ge=0)

    # How long a tenant's or person's limit overrides (app/agent/cost/budget_policies.py) are cached
    # per process. They are read before every turn, so this trades promptness for a database
    # round trip per turn: an override, including a SUSPEND, reaches a running worker within
    # this many seconds. 0 disables the cache (every turn reads the table).
    budget_policy_refresh_seconds: int = Field(default=30, ge=0)

    # Model prices come from LiteLLM's `GET /model/info` (app/agent/cost/pricing.py),
    # which merges its cost map with any `model_info` a deployment sets in the
    # LiteLLM config. A price is trusted for this long before it is read again,
    # so a change in the proxy's pricing is picked up without a restart.
    # Operational, like request_timeout_seconds: not a spend ceiling.
    pricing_refresh_seconds: int = 3600

    # What the tenant allowance does when it cannot READ the ledger (app/agent/cost/budgets.py).
    # "open" serves the turn — a ledger outage must not also take every turn down — and
    # counts the failure (alert TenantAllowanceUnenforced), but it means every turn that hits
    # the failure ran with no daily cap. "closed" refuses the turn instead
    # (ErrorCode.BUDGET_CHECK_UNAVAILABLE), for deployments that would rather be unavailable
    # than unmetered. A decision a deployment should make on purpose; the default keeps
    # today's behaviour.
    budget_check_failure_policy: Literal["open", "closed"] = "open"

    # Per-call usage events (app/agent/cost/usage_events.py, postgres-init/19-usage-events.sql): the
    # meter of every model call, which is (specs/010 T030) the spend the dollar caps and GET /usage sum. It used to be an emergency kill switch; with the caps reading the same
    # rows, switching the writes off would make every cap read $0 and stop enforcing without a sound, so
    # `false` is refused at startup (`_usage_events_are_the_spend_the_caps_read`). The field remains so
    # that the refusal can say why, instead of an old `.env` line being quietly ignored. A failed write
    # never fails a turn; it is counted and alerted (UsageEventWriteFailing).
    usage_events_enabled: bool = True

    # Reconciliation of the meter with the LLM gateway (specs/010 PR 6, app/agent/cost/usage_reconcile.py, `make usage-reconcile`): the app's events against the
    # gateway's spend log. A difference is drift only above the LARGER of the two tolerances: the fixed one stops a tenant that spent a cent
    # from being reported over rounding, the percentage stops a busy tenant's rounding (the gateway and the events round differently) from
    # being reported as a gap. SC-001's "stated tolerance". The wallet check is the billing package's (`credit-billing-reconcile`,
    # `CREDIT_RECONCILE_*`).
    usage_reconcile_tolerance_usd: Decimal = Field(default=Decimal("0.01"), ge=0)
    usage_reconcile_tolerance_pct: Decimal = Field(default=Decimal("1"), ge=0, le=100)
    # The newest minutes are left out: the gateway writes its spend log in batches, so comparing the very latest traffic reports drift that is
    # only latency. Keep it above request_timeout_seconds plus the gateway's batch interval.
    usage_reconcile_settle_seconds: int = Field(default=900, ge=0)
    # How many whole UTC days back each run looks. Short on purpose: a run that re-reads a year of spend logs every few hours is a load on the
    # gateway database, and a gap older than this was already reported by every run since it appeared.
    usage_reconcile_lookback_days: int = Field(default=2, ge=1, le=35)
    usage_reconcile_interval_seconds: int = Field(default=6 * 3600, ge=60)
    # The ceiling on gateway pages (1000 rows each) read per run. A window with more spend-log rows than this is reported as INCOMPLETE rather
    # than compared as if it were whole: a truncated sum would show every tenant as under-metered.
    usage_reconcile_gateway_max_pages: int = Field(default=200, ge=1)

    @model_validator(mode="after")
    def _usage_events_are_the_spend_the_caps_read(self) -> "Settings":
        if not self.usage_events_enabled:
            raise ValueError(
                "USAGE_EVENTS_ENABLED=false is no longer allowed: the dollar caps and GET /usage sum the usage events "
                "(specs/010 T030), so with none written every cap would read $0 and silently stop enforcing. "
                "Remove the line; to relieve a hurting write path, fix the database, not the meter"
            )
        return self

    # How long usage EVENTS are kept by scripts/jobs/usage_events_sweep.py (spec D7; nothing trimmed them, and the caps and the
    # reconciliation read them). The floor is the same as the ledger's for the same reason: a window something still reads must
    # never lose spend, so a smaller value is refused at startup. 400 days keeps a year-on-year view. An event whose export never
    # finished is kept whatever its age (see the module), and the wallet's debits are never touched.
    usage_event_retention_days: int = Field(default=400, ge=USAGE_EVENT_MIN_RETENTION_DAYS)

    # How long a conversation is kept after its last message, for scripts/jobs/checkpoint_sweep.py (PRODUCTION_REVIEW.md R11): its checkpoints (every step of every turn,
    # the whole message list again at each change) and its row in the session directory. 0 is off, the default, so nothing is deleted until an operator chooses a number.
    # Not a billing record (the usage events and the wallet are untouched) and not the person's cross-session memories (MEMORY_RETENTION_DAYS).
    checkpoint_retention_days: int = Field(default=0, ge=0)

    # What a turn does when the chat model has NO known price. Every dollar
    # ceiling above multiplies tokens by a price, so an unpriced model makes
    # them all read $0 — the failure is silent by construction. "allow" keeps
    # serving and surfaces it (agent_unpriced_usage_total + an alert); "block"
    # refuses the turn up front (ErrorCode.MODEL_UNPRICED), which is the right
    # production setting once spend is real. A model that is genuinely free
    # (Ollama) is NOT unpriced — LiteLLM reports it as a known $0.
    unpriced_model_policy: Literal["allow", "block"] = "allow"

    # Outermost per-turn wall-clock bound (app/agent/runtime/core.py) — catches a
    # turn stuck inside one slow LLM/tool call, which MAX_ITERATIONS/
    # RECURSION_LIMIT never see. Configurable (unlike the cost/token
    # ceilings, which are code-level constants bounding spend): it's a pure
    # operational timeout, and a slow backend has a legitimate reason to
    # widen it. `tests/live/conftest.py` overrides this since a small
    # model's inference time on shared CI can exceed the 60s local default.
    request_timeout_seconds: int = 60

    # How long the chat client waits for the gateway to send ANYTHING: the longest silence between bytes (on a streamed answer
    # between chunks), not the length of the answer. Unset means request_timeout_seconds, so nothing changes for a turn until an
    # operator lowers it; the cron jobs that call the model outside a turn get a bound for the first time. A hosted model is
    # better served by about 30, which leaves room for one retry inside a 60 s turn; a cold local model can take longer than that
    # to send its first token, which is why the default is not 30. Never above request_timeout_seconds (PRODUCTION_REVIEW.md R06).
    llm_read_timeout_seconds: float | None = Field(default=None, gt=0)
    # Retries the OpenAI SDK makes inside one call. Off: the graph's AGENT_RETRY_POLICY (three attempts, and it knows what must
    # not be repeated) and the gateway's num_retries (it sees Retry-After) were already retrying, and a third layer multiplies
    # them: 3 x 3 x 3 = 27 calls to the provider for one logical call during an outage (pattern 7).
    llm_sdk_max_retries: int = Field(default=0, ge=0, le=5)
    # The longest a call the router sent to the medium or strong tier may stay SILENT before that call is repeated on `chat`. Its own,
    # shorter bound: the general one is the whole turn by default, so a routed model that never answered took the turn with it and left no
    # time to fall back (pattern 68). Never more than the general bound, nor than half the turn, whatever is set here.
    routed_llm_read_timeout_seconds: float = Field(default=30.0, gt=0)

    @field_validator("public_web_url")
    @classmethod
    def _the_public_web_url_is_an_address_and_nothing_more(cls, value: str) -> str:
        # Messages name the variable, never its value (pattern 59). It is printed into a Slack message, so it must be plain http(s): no credentials, no query, no fragment.
        value = value.strip()
        if not value:
            return ""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("PUBLIC_WEB_URL must be an http(s) address with no credentials, query or fragment (e.g. https://app.example.com)")
        return value.rstrip("/")

    @field_validator("llm_read_timeout_seconds", mode="before")
    @classmethod
    def _a_blank_read_timeout_is_unset(cls, value: object) -> object:
        # `LLM_READ_TIMEOUT_SECONDS=` in an env file, or compose's `${LLM_READ_TIMEOUT_SECONDS:-}`, is "not set", as for every other optional line.
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _the_llm_read_timeout_fits_inside_a_turn(self) -> "Settings":
        # Messages name the variables, never their values (pattern 59).
        if self.llm_read_timeout_seconds is not None and self.llm_read_timeout_seconds > self.request_timeout_seconds:
            raise ValueError(
                "LLM_READ_TIMEOUT_SECONDS must not exceed REQUEST_TIMEOUT_SECONDS: a call that may stay silent longer than the whole turn "
                "is never the one that times out. Lower it, or leave it unset to follow the turn's limit"
            )
        return self

    @property
    def effective_llm_read_timeout_seconds(self) -> float:
        return float(self.llm_read_timeout_seconds if self.llm_read_timeout_seconds is not None else self.request_timeout_seconds)

    @property
    def effective_routed_llm_read_timeout_seconds(self) -> float:
        return min(self.routed_llm_read_timeout_seconds, self.effective_llm_read_timeout_seconds, self.request_timeout_seconds / 2)

    # Wall-clock cap on ONE nested subagent run (app/agent/tools/run_subagent.py,
    # GRAPH_PATTERNS.md pattern 46) — same operational-timeout category as
    # request_timeout_seconds above, not a spend/safety ceiling, so it's
    # configurable the same way. Used to be a hardcoded module constant;
    # moved here after a real CI failure (test-live, 2026-09-21):
    # tests/live/conftest.py already widens request_timeout_seconds for a
    # small model's CPU-only inference in that fixture's Ollama container,
    # but had no way to reach this SEPARATE, inner timeout at all — a real
    # run_subagent turn's own nested agent decision alone was measured
    # taking well over 45s under that same CPU-only constraint, so the
    # outer widening never helped the one timeout actually firing.
    subagent_timeout_seconds: int = 45

    # Object storage for uploaded documents (app/adapters/outbound/minio/object_store.py) —
    # Any S3-compatible server: RustFS in the dev stack (docker-compose's `rustfs` service, whose root keys are these two), Spaces in production. The names say MINIO_ because the
    # client is the MinIO SDK, which speaks plain S3.
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "ingest-uploads"
    minio_secure: bool = False  # plain http:// for local docker-compose; a real deployment sets this True

    # Telegram channel (app/adapters/inbound/channels/telegram/bot.py, pattern 42) — empty by
    # default so the bot refuses to start rather than run with no way to
    # authenticate. Create a bot via @BotFather. The one surface in this app
    # that necessarily reaches the public internet.
    telegram_bot_token: str = ""

    # The domain (app/domains/registry.py) a CLIENT process talks to: the CLI and telegram.py. An unknown name fails at startup.
    # The API picks per request (X-Domain); a worker serves the domains in `agent_worker_domains` below.
    agent_domain: str = "ecorp"

    # The domains ONE agent_worker.py process serves: comma-separated registry names, or `all`. It reads each one's requests stream
    # (jobs.py::requests_stream_key) and runs the job on that domain's graph, all under `agent_worker_max_concurrency` below.
    # An unknown name fails at startup.
    agent_worker_domains: str = "ecorp"

    # Ops bot (app/domains/ops/) — queries this repo's own Prometheus
    # (`make obs-up`) via its HTTP query API for the "pull metrics
    # dashboards" tool. Not the otel-collector's OTLP port — that's a push
    # target, not queryable.
    prometheus_url: str = "http://localhost:9090"

    # Sandbox session defaults (app/domains/shared/sandbox_session.py, shared by
    # ops/support/sales, pattern 50) — image and lifetime for the one
    # OpenSandbox sandbox each investigation thread lazily creates and
    # reuses. A fresh sandbox has NO network egress by default, so needed
    # packages are baked into a custom image instead (deploy/images/sandbox.Dockerfile,
    # `make sandbox-build`, currently python:3.12-slim + numpy + pandas) —
    # bump both if a real deployment needs more. No domain prefix: sandbox
    # creation was never ops-specific, only its original wiring was.
    sandbox_image: str = "graph-agent-core-sandbox:latest"
    sandbox_ttl_seconds: int = 1800  # 30 min — enough for several human-approval
    # pauses, short enough that an abandoned sandbox doesn't linger.

    # Team-channel notifications (app/adapters/outbound/notify/team_channel.py) — used by the ops
    # bot's post_to_team_channel and support/sales's escalate/handoff tools.
    # Empty by default: degrades to a local file+log sink rather than
    # refusing to start (opposite posture from TELEGRAM_BOT_TOKEN) — a demo
    # sink nobody's on-call actually depends on.
    slack_webhook_url: str = ""
    # Connectors a tenant sets up on the Connectors page (docs/CHANNEL_PATTERNS.md 137): its own Slack channels for the same notices. `connectors_admins` is a comma-separated list of
    # principals allowed to change them; empty (the default) lets every signed-in person of a tenant do it, because this app has no role model to ask.
    connectors_admins: str = ""
    max_connectors_per_tenant: int = 10
    # The web client's public address. A notice that reaches people outside the app (the team channel, a connector) ends with a link back to it; empty (the default)
    # leaves the link out, so a deployment that has not said where its web client is sends the same text as before.
    public_web_url: str = ""
    # Shared sessions (specs/031, docs/ACCESS_PATTERNS.md 140 to 142). A conversation is its owner's alone EXCEPT in a domain listed here: there, other people of the
    # same tenant may read it, continue it or answer its approvals according to the roles on their sign-in token. Empty (the default) is the feature off. Every list is
    # comma-separated; a role name is compared character for character with the `roles` claim the front door verified (AUTHLIMIT_ROLES_CLAIM), never with anything a
    # request carries. A role listed bare (`team-approver`) counts in every shared domain; `inbox=mail-approver|mail-lead,ops=oncall` names roles for one domain, so each
    # team answers for its own. An approver can read, continue and answer; a reader can read, and continue only while `shared_session_readers_can_continue` is on. Nobody
    # but the owner deletes one.
    shared_session_domains: str = ""
    shared_session_reader_roles: str = ""
    shared_session_approver_roles: str = ""
    shared_session_readers_can_continue: bool = False
    # Who may change a tenant's knowledge base through the API (docs/ACCESS_PATTERNS.md 169): `POST /ingest/upload` and `DELETE /ingest/documents`. Comma-separated role
    # names, compared character for character with the `roles` claim the front door verified. Empty (the default) means nobody, so a person of the tenant who holds no
    # role cannot add or delete a document. Not applied in header mode, which has no verified identity at all.
    knowledge_editor_roles: str = ""
    # The domains whose documents are read into knowledge pages (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224). Comma-separated. Empty (the default) reads none: every uploaded
    # document costs a few more model calls, and somebody has to review what comes out. An untagged document is read when any staff domain is named.
    knowledge_page_domains: str = ""
    # The gateway alias that reads them. Empty means the chat model. In the measurement a hosted model found about three times the facts of the local 7b.
    knowledge_page_model: str = ""
    # Who is staff (docs/ACCESS_PATTERNS.md 172): a person whose verified `roles` claim holds one of these may open a domain built for the team (`audience="staff"`: Ecorp, ops,
    # sales, support). A domain built for customers (`audience="public"`, `support-public`) is open to any signed-in person of the tenant. Empty (the default) names no
    # staff and turns the check off, so a deployment with no customers behaves as before; set it before a customer can sign in. Not applied in header mode, nor to a
    # registered platform's user, whose domains the front door already limits (specs/026).
    staff_roles: str = ""
    # The domains this deployment shows at all (docs/ACCESS_PATTERNS.md 194): a name outside the list is not in the runtime card and an `X-Domain` naming it is refused like an unknown one. Empty
    # (the default) shows every registered domain. A deployment built for one use sets it (the finance demo: `finance`), so a person never lands in an example assistant. It hides, it does not
    # remove: the code stays registered, and the worker pool that serves a domain is `AGENT_WORKER_DOMAINS`'.
    enabled_domains: str = ""
    # Whether the staff support domain also reads what was published for customers (the documents tagged for `support-public`). On by default: the people who answer the
    # customer's escalation should see the same pages the customer's agent quoted.
    support_sees_public_knowledge: bool = True
    # How many tickets one customer may open through `support-public` in a rolling day (docs/ACCESS_PATTERNS.md 172). A ticket is a row the team must read, so a customer who
    # could open them without limit could fill the queue. The front door's rate limit is per request; this is per ticket. 0 turns the tool off.
    public_tickets_per_day: int = 5

    # System runs (specs/032, docs/ACCESS_PATTERNS.md 143 to 145): a deployment's own pipeline (a mail watcher) starts an agent turn through the API with no person
    # asking. Off until BOTH are named: the roles a service account's verified token must carry, and the domains it may start runs in. A run PAUSES at a write for
    # the approver roles of its domain (SHARED_SESSION_APPROVER_ROLES); it never declines and never approves by itself.
    system_run_roles: str = ""
    system_run_domains: str = ""
    # Autonomous mode for a run (constitution Principle II): only in these domains, only when the event asks, and only for what AUTO_APPROVE_TOOLS already names.
    system_run_autonomous_domains: str = ""
    system_run_max_per_hour: int = Field(default=30, ge=1)  # per tenant: runs started in the last hour; over it a start is a 429
    system_run_max_open: int = Field(default=20, ge=1)  # per tenant: runs in progress or paused; over it a start is a 429, so a pile of unanswered pauses is bounded
    system_run_pause_expiry_hours: int = Field(default=24, ge=1)  # a pause nobody answered in this long is cancelled, never approved

    # The finance payment-control assistant (docs/FINANCE_CONTROL.md). A hold only blocks, but a model that proposes dozens in a day is wrong or manipulated, and each one stops a vendor being paid.
    finance_max_holds_per_day: int = Field(default=25, ge=1)  # per tenant and person: holds proposed in the last 24 hours (released ones count); over it a hold is refused until a person raises it
    # A callback for a hold on changed bank details must go to a number the vendor had on file BEFORE the email (docs/TOOL_PATTERNS.md 196). One added after the tenant's first load of vendors must also have been
    # on file this many days before the email: changing a vendor's phone and then its bank account is one attack in two steps. 0 trusts any number that was on file before the email.
    finance_callback_min_age_days: int = Field(default=7, ge=0)
    # A phone or an email that REPLACED another this many days before a bank-change email (or after it) is a change sequence (docs/TOOL_PATTERNS.md 196): the team is told, and a replacement made inside
    # the window cannot be the number a callback goes to, whatever its age. The first load of vendors and a vendor's first number are never replacements.
    finance_contact_change_window_days: int = Field(default=30, ge=1)
    # The payment run (docs/TOOL_PATTERNS.md 198): the name on the bank file, and the account each currency is paid FROM, `EUR=DE89370400440532013000:COBADEFFXXX,USD=GB82WEST12345698765432` (the BIC is optional).
    # An operator's setting and never the model's: a run that named its own paying account would be a way to move money out of any account. Empty: no run is written.
    finance_payer_name: str = ""
    finance_payer_accounts: str = ""
    # US dollars by ACH (docs/TOOL_PATTERNS.md 201): `<the bank's routing number>:<the company identification the bank gave the client>:<the bank's name>`, e.g. `021000021:1234567890:JPMORGAN CHASE`. Set, a run
    # of US dollar payments is a NACHA file (credits only; the bank's agreement offsets the client's account) and needs no USD entry above; unset, US dollars go in the SEPA file like any other currency.
    # An operator's setting and never the model's, like the paying accounts.
    finance_ach_origin: str = ""
    # An invoice in a run prepared within this many days is not paid by another run: the first run is still waiting for the bank. After it, a run that never reached the bank no longer blocks the invoice.
    finance_run_wait_days: int = Field(default=5, ge=1)

    # The finance-jobs container (scripts/jobs/finance_jobs.py): one loop that reads the drop folder, runs the mail watcher and starts the daily bank check, for the tenant `MAIL_WATCH_TENANT` names.
    finance_jobs_tick_seconds: int = Field(default=10, ge=1)  # how often the loop looks at the drop folder; a file waits at most this long
    finance_jobs_mail_every_seconds: int = Field(default=300, ge=0)  # one mail-watcher pass this often; 0 leaves the mail to the host's cron
    finance_jobs_daily_at: str = "01:30"  # UTC, HH:MM: the daily bank check for yesterday starts at the first tick after it; empty leaves it to the host's cron
    # The drop folder: a file put under `<prefix>/inbox/<kind>/` in the object store (kind: statements, bills, vendors, batches) is read, stored and told to the team, then moved to `done/` or `refused/`.
    finance_drop_prefix: str = "finance-drop"
    finance_drop_format: str = "iso"  # how a CSV file writes dates and numbers (a preset of statement_files.CSV_PRESETS: us, uk, eu, de, iso, ...); an MT940 or camt.053 file says it itself
    finance_drop_currency: str = ""  # the currency of a CSV's amounts when the file has no currency column: a CSV statement needs it, a bill file may do without
    finance_drop_account: str = "main"  # the ledger's name for the account of a CSV statement, which names none

    @field_validator("finance_jobs_daily_at")
    @classmethod
    def _the_daily_check_time_is_a_time(cls, value: str) -> str:
        # The message names the variable, never its value (pattern 59).
        value = value.strip()
        if value and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("FINANCE_JOBS_DAILY_AT must be a time of day, HH:MM in UTC (e.g. 01:30), or empty")
        return value

    # The team mailbox (specs/033): a watcher (`make mail-watch`) that triages a shared inbox and starts a system run, through the API, for each message the team must decide.
    # Off until MAIL_WATCH_TENANT is set. It reads one mailbox for one tenant, and acts as a service account: a Casdoor user of that tenant holding a SYSTEM_RUN_ROLES role.
    mail_watch_tenant: str = ""
    mail_watch_mailbox: str = ""  # the mailbox's address: the label its rows carry, and whose own mail is skipped
    mail_watch_username: str = ""  # the service account's login at the authorization server; it signs in headlessly each run, no token is stored
    mail_watch_password: str = ""
    mail_watch_max_per_run: int = Field(default=50, ge=1, le=500)  # messages fetched, decided and started per pass; the rest wait for the next (a flood is bounded)
    mail_watch_backfill_hours: int = Field(default=24, ge=1)  # how far back the first pass, and a pass that lost its cursor, looks
    mail_watch_autonomous: bool = False  # ask for autonomous mode for a `clean` message; the API still honours it only in SYSTEM_RUN_AUTONOMOUS_DOMAINS (constitution Principle II)
    # category=domain:playbook, comma separated. A category with no entry, or a domain not in SYSTEM_RUN_DOMAINS, is "unplaced": a digest line, no run.
    mail_routes: str = (
        "complaint=support:mail-customer-complaint,outage=ops:mail-incident-report,lead=sales:mail-inbound-lead,vendor_bank_change=finance:mail-vendor-bank-change,vendor_billing=finance:mail-vendor-question"
    )
    mail_known_domains: str = ""  # domains the team deals with (customers, vendors, the company's own): a sender that is ALMOST one of them is a lookalike
    mail_body_max_chars: int = Field(default=20_000, ge=1_000, le=200_000)  # what is stored of a message's text; the rest is cut and the row says so
    mail_retention_days: int = Field(default=30, ge=1)  # a stored message, body included, is deleted this long after it was received
    mail_spike_threshold: int = Field(default=10, ge=2)  # messages from one sender domain within an hour that count as a spike
    # Gmail, read-only (scope gmail.readonly): an OAuth client and the mailbox owner's refresh token, in the watcher's environment ONLY. A worker and the API never hold them.
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""
    # Where the watcher reads mail: `gmail`, or `mailpit`, a local mail sink with a REST API that the demo sends to (specs/034, `make mail-demo`). `mailpit` is refused unless
    # ENVIRONMENT is `dev`, so a production deployment cannot be pointed at a sink by one setting (app/bootstrap.py).
    mail_source: Literal["gmail", "mailpit"] = "gmail"
    mailpit_url: str = "http://localhost:8025"  # its REST API and web inbox
    mailpit_smtp: str = "localhost:1025"  # where the demo sends; the watcher never sends
    # `dev` turns on what only a developer's stack may have: the Mailpit mail source and the mail demo's reset. Anything else, the default included, is production.
    environment: Literal["dev", "production"] = "production"

    # How long POST /chat/stream/queued's own submission-dedup window stays
    # open (app/adapters/outbound/redis/queue.py::claim_or_get_existing_submission) — an
    # identical (thread_id, text, images, require_approval, read_only) resubmission within this window
    # reuses the first attempt's request_id instead of publishing a second,
    # independent turn (see that function's own docstring for the gap this
    # closes: the thread lock alone doesn't cover a retry that arrives
    # after the first attempt already finished). Short on purpose: long
    # enough to absorb a client's own network-level retry (typically well
    # under a few seconds), short enough that a user who genuinely re-sends
    # the exact same short message on purpose a bit later isn't silently
    # merged into their earlier one.
    chat_submit_dedup_ttl_seconds: int = 10
    # The most conversations one `GET /chat/approvals` reads: those marked as possibly waiting, then those nothing was recorded about (pattern 123). Each is a checkpoint read.
    chat_approvals_scan_limit: int = Field(default=50, ge=1, le=200)

    # How long a queued chat job may go with no event AND no worker holding its
    # conversation's lock before the reader reports that nobody took it
    # (app/adapters/outbound/redis/queue.py::read_results), after which the job is withdrawn and never runs. Not a bound on the
    # turn: that is request_timeout_seconds, enforced worker-side. Without it a
    # job nobody will ever answer (no agent-worker for the domain, or a failed
    # publish behind a dedup claim) hangs the SSE response for ever.
    # Generous relative to a cold model's first-token latency, the same
    # margin agent_worker_reclaim_idle_seconds reasons from.
    chat_first_response_deadline_seconds: int = 30
    # How long a chat event stream may be silent before the API sends an SSE comment (`: keepalive`). A tool runs up to 15 s (a subagent 45 s) and a job can wait up to
    # the deadline above for a worker, and in that time the response carried no bytes at all, which some proxies and load balancers treat as a dead connection
    # (PRODUCTION_REVIEW.md R13). It must be shorter than the shortest idle timeout in front of the API.
    sse_keepalive_seconds: int = Field(default=15, ge=1)

    # Turn hints (specs/035, RUNTIME_PATTERNS.md 168): `GET /chat/events` tells an open page that a turn started or ended in a conversation it may read, so it
    # stops asking. Off until the operator turns it on: with it off the endpoint is a 404 and no worker publishes, and the web client polls as before.
    hints_enabled: bool = False
    hints_max_per_person: int = Field(default=5, ge=1, le=50)  # open streams for one person in one tenant (tabs); one over is a 429
    # How long one stream lives before the server ends it and the client reconnects. This is what re-checks a person's roles (the front door verified them once,
    # at connect), what spreads load after a deploy, and the longest a revoked person keeps hearing hints.
    hints_max_age_seconds: int = Field(default=600, ge=30)
    hints_keepalive_seconds: int = Field(default=20, ge=1)  # an idle stream gets an SSE comment this often; below the shortest idle timeout in front of the API
    hints_queue_size: int = Field(default=64, ge=4)  # hints held for one slow reader; past it they are replaced by one "resync" (a page that refetches everything)

    # Same idea as chat_first_response_deadline_seconds above, against
    # app/adapters/outbound/redis/ingest_queue.py's own results stream — but ingest jobs
    # publish a `started` event almost immediately after picking up a job
    # (well before extraction/embedding, which CAN legitimately run for
    # minutes on a large PDF — see ingest_worker_reclaim_idle_seconds's
    # own comment on why THAT stays deliberately unbounded). This deadline
    # only ever needs to cover "was this job picked up by any worker at
    # all," never the job's own real duration, so it stays short despite
    # ingest's own generally generous timeouts.
    ingest_first_response_deadline_seconds: int = 30

    # Concurrent turns ONE agent_worker.py process runs at once
    # (asyncio.Semaphore-bounded). Env-configurable so load tests can dial it
    # without a redeploy — production sizing depends on the downstream LLM
    # backend's real concurrency (see loadtest/fake_llm_server.py on Ollama's
    # `-np 1` ceiling vs a genuinely concurrent backend).
    agent_worker_max_concurrency: int = 10

    # app/adapters/outbound/postgres/checkpointing.py::PgCheckpointing.open's AsyncConnectionPool size.
    # Raising this ALONE won't raise checkpoint throughput past one
    # connection's worth: AsyncPostgresSaver wraps every checkpoint I/O in
    # one `asyncio.Lock()` per saver instance guarding pool.connection()
    # itself (verified against langgraph's source) — only one turn's
    # checkpoint I/O is ever in flight per process regardless of pool size.
    # Real additional throughput comes from more agent_worker.py REPLICAS
    # (pattern 43), each with its own saver/lock. Still worth matching to
    # agent_worker_max_concurrency so the two numbers don't drift apart.
    checkpointer_pool_max_size: int = 10

    # app/platform/sql_store.py's AsyncConnectionPool size: the connections ONE process may hold for the application's own tables (the stores, the
    # meter, the idempotency guard). It was a literal 10. Behind PgBouncer a client connection costs the pooler a few KB, not Postgres a
    # backend, so the server-side bound is the pooler's pool size and not this number times the replicas (WORKER_CONCURRENCY.md).
    appdata_pool_max_size: int = Field(default=10, ge=1)

    # Concurrent ingest jobs ONE ingest_worker.py process runs at once, same
    # asyncio.Semaphore shape as agent_worker_max_concurrency. Blocking
    # stages (MinIO download, PDF/DOCX extraction) run via asyncio.to_thread,
    # which overlaps I/O but doesn't parallelize CPU-bound extraction (GIL).
    # Matched to the same default (10) as a starting point, not backed by
    # "matches backend concurrency" reasoning like the worker setting above;
    # lower it (and add replicas) if extraction, not I/O, dominates.
    ingest_worker_max_concurrency: int = 10

    # How often agent_worker.py/ingest_worker.py each poll XAUTOCLAIM for entries abandoned by a worker that
    # died mid-job (streams.py::reclaim_stale_entries); a crash otherwise leaves the entry PENDING, unacked and
    # never redelivered, silently losing the request. Silently republished, up to MAX_AUTO_RECLAIM_RETRIES
    # times: reclaimed "cancel" and "resume" jobs, ingest jobs (idempotent by construction), and "turn" jobs
    # the checkpoint says are unfinished (`_classify_reclaimed_turn`: a turn whose own HumanMessage is
    # checkpointed is CONTINUED, not restarted, so a completed mutating call is never re-asked of the LLM
    # under a new tool_call_id). Everything else (a finished turn, one paused at an approval, an unreadable
    # checkpoint or payload, a job out of retries) is surfaced as an error on its results stream and archived
    # to a dead-letter stream, because re-running it could duplicate a side effect or double-record a cost:
    # the reason process_request/process_job always ack instead of blindly redelivering.
    worker_reclaim_interval_seconds: int = 60

    # How old an entry on a requests stream may be before a worker's reclaim pass drops it (`workers/streams.py::trim_stale_entries`): the safety net for
    # entries acknowledged before `ack_and_delete` existed, or by a process that died between the ack and the delete. An entry this old was never going to be
    # served: the API stops waiting for a first event after chat_first_response_deadline_seconds (30 s). It must exceed both reclaim idles, because a trim
    # drops pending entries too (a validator holds that). Not a stream length cap: `XADD MAXLEN` under a backlog deletes jobs nobody has run (R04).
    requests_stream_max_age_seconds: int = Field(default=86400, ge=3600)

    # How long an entry must sit claimed-but-unacked before its original consumer is presumed dead (not just slow) and it is reclaimed. It must exceed the
    # longest a live job can hold an entry: a turn is bounded by request_timeout_seconds, and an UNATTENDED one runs up to 1 + unattended_max_decline_rounds
    # streams, each with its own limit (runtime/stream.py::_decline_every_pause), so 60 x 4 = 240 s by default. A validator refuses a configuration where it
    # does not, by at least 30 s (the shipped 300 clears 270): raising REQUEST_TIMEOUT_SECONDS alone made a healthy turn "reclaimed" and run twice
    # (pattern 99). Nothing about a turn that is waiting for a free worker slot counts here: a worker reads only what it can start (agent_worker.py::run).
    agent_worker_reclaim_idle_seconds: int = 300

    # Ingest jobs have no overall wall-clock timeout at all (a large
    # PDF/DOCX can legitimately run for minutes) — this default is
    # generous accordingly, not derived from request_timeout_seconds the
    # way the agent worker's own default is.
    ingest_worker_reclaim_idle_seconds: int = 900

    # Cap on how many times a single job may be automatically re-published
    # after being reclaimed from a crashed worker (agent_worker.py::
    # _handle_reclaimed_job), even when it's otherwise judged safe to
    # retry — bounds the damage a "poison pill" request (one that reliably
    # crashes whichever worker picks it up) can do: without a cap it would
    # loop crash-worker/reclaim/retry forever instead of eventually
    # landing in the dead-letter stream for a human to look at. 1 means
    # "try again exactly once."
    max_auto_reclaim_retries: int = 1

    # app/agent/runtime/stream.py::astream_events_turn_unattended — how many
    # times an UNATTENDED caller (app/adapters/inbound/channels/telegram/bot.py: no approve/reject UX)
    # auto-declines a pause on one turn before giving up and CANCELLING the run.
    # The model can re-request a declined write; each re-request pauses the
    # conversation again, and an unattended channel can never resolve a pause —
    # so without a ceiling the conversation was left stranded (every later
    # message refused with "pending approval"). 3 lets a model that merely
    # retries once or twice find its way to a plain answer; a model that keeps
    # asking is cancelled with an explicit "needs a person's approval" reply
    # rather than looping. Bounded, never unbounded (constitution Principle V).
    unattended_max_decline_rounds: int = 3

    @model_validator(mode="after")
    def _the_history_budgets_stay_in_order(self) -> "Settings":
        if not self.history_token_floor < self.history_token_ceiling <= self.context_window_tokens:
            raise ValueError(
                "HISTORY_TOKEN_FLOOR must be below HISTORY_TOKEN_CEILING, and HISTORY_TOKEN_CEILING at or below CONTEXT_WINDOW_TOKENS: a floor at the ceiling "
                "summarizes on every turn, and a ceiling past the window never summarizes in time"
            )
        return self

    @model_validator(mode="after")
    def _the_queue_timings_stay_in_order(self) -> "Settings":
        # Messages name the variables, never their values (pattern 59).
        longest_job = self.request_timeout_seconds * (1 + self.unattended_max_decline_rounds)
        if self.agent_worker_reclaim_idle_seconds < max(longest_job, THREAD_LOCK_TTL_SECONDS) + 30:
            raise ValueError(
                "AGENT_WORKER_RECLAIM_IDLE_SECONDS must exceed REQUEST_TIMEOUT_SECONDS x (1 + UNATTENDED_MAX_DECLINE_ROUNDS), the longest an unattended turn "
                "runs, and the conversation lock's lifetime, each by at least 30 s: a job still running is otherwise reclaimed and run a second time. Raise it, "
                "or lower the others"
            )
        if self.requests_stream_max_age_seconds <= max(self.agent_worker_reclaim_idle_seconds, self.ingest_worker_reclaim_idle_seconds):
            raise ValueError(
                "REQUESTS_STREAM_MAX_AGE_SECONDS must exceed AGENT_WORKER_RECLAIM_IDLE_SECONDS and INGEST_WORKER_RECLAIM_IDLE_SECONDS: the trim drops pending "
                "entries too, so a job that could still be reclaimed would be deleted first"
            )
        return self

    # Cap on app/adapters/outbound/redis/queue.py::get_client()'s connection pool —
    # redis-py's default (100) is easy to blow through since every
    # POST /chat/stream/queued SSE connection holds a pooled connection for
    # its turn's full blocking-read duration (XREAD BLOCK), not a quick
    # round trip. Verified: 250 concurrent requests against the redis-py
    # default produced an 82% MaxConnectionsError failure rate past ~100.
    # Comfortably above normal load-test needs, still finite so one process
    # can't exhaust Redis's own maxclients.
    redis_max_connections: int = 300

    # Comma-separated CORS allowed origins, or "*" (default — fine for a
    # local demo; the built-in web UI is same-origin and never needs CORS).
    # A real multi-origin deployment narrows this (see deploy/prod/prod.env.example).
    cors_allowed_origins: str = "*"

    # How the API learns WHO is calling (app/adapters/inbound/api/deps.py::get_ctx; specs/018). In `identity` mode (the default) it trusts one thing: the
    # short-lived signed identity the front door (the authlimit service) puts on a request it has verified, checked against the front
    # door's published public keys (app/platform/internal_identity.py). The client's own X-Tenant-Id / X-Principal-Id are ignored. In `headers`
    # mode it trusts those two headers as it always did: for the hermetic tests and for running the API directly with no front door, and
    # NEVER for a deployment a stranger can reach (a client can send any header value). It is announced loudly: a startup warning, the gauge
    # `agent_api_auth_mode` and the alert `ApiHeaderAuthMode`. Chosen explicitly, never inferred: an unset variable is `identity`.
    auth_mode: Literal["identity", "headers"] = "identity"
    # Where the front door publishes the public half of its signing keys (`/internal/jwks.json` on the authlimit service). Required in
    # `identity` mode: the API refuses to START without it (app/platform/internal_identity.py::check_settings), not on the first request.
    authlimit_keys_url: str = ""
    # How long a fetched key set is trusted before the next fetch. A key that was rotated in is picked up on the next unknown `kid` regardless
    # (at most one fetch every ten seconds, so a caller cannot turn made-up key ids into load on the front door).
    authlimit_keys_cache_seconds: int = Field(default=60, ge=10, le=3600)
    # How much longer the last key set keeps being trusted when the front door cannot be reached to refresh it. Zero means not at all (every
    # failed refresh is an outage). The cost of waiting is that a key withdrawn for compromise stays trusted for this long; the benefit is that
    # one dead authlimit replica behind a round-robin name does not turn every request into a 503. Past it the API refuses (503), never guesses.
    authlimit_keys_stale_grace_seconds: int = Field(default=600, ge=0, le=3600)
    # The built-in web page's sign-in (web/src/features/auth/; identity mode only): where the authorization server is (the `iss` a token carries),
    # the audience the page asks the token for (RFC 8707 `resource`; the front door refuses a token for any other), and the scope. They must be
    # what the front door was started with (AUTHLIMIT_ISSUER, AUTHLIMIT_AUDIENCE, AUTHLIMIT_REQUIRED_SCOPE); the defaults are the local stack's.
    web_auth_issuer: str = "https://auth.localhost:8443"
    web_auth_audience: str = "https://api.localhost:8443"
    web_auth_scope: str = "api:chat"

    # The CLI and the Telegram channel are clients of the chat API through the front door (specs/020; app/adapters/inbound/channels/door.py). Where they
    # send a turn: the front door's address (`https://api.localhost:8443` on the local stack), or the API itself in header mode. They sign in
    # at `web_auth_issuer` for `web_auth_audience` and `web_auth_scope`, as the web page does. `channel_ca_file` is the PEM of the CA that
    # signed the door's certificate when it is not in the system store (`make front-door-ca` exports Caddy's local root); empty = system store.
    channel_api_url: str = "http://localhost:8000"
    channel_ca_file: str = ""
    # The CLI signs in with a browser and a one-shot listener on this loopback port, registered as a redirect URI of the tenant's chat client
    # (scripts/tools/front_door_bootstrap.py): the authorization server compares redirect URIs exactly, so the port cannot be chosen per run.
    channel_cli_callback_port: int = Field(default=33420, ge=1024, le=65535)
    # The tenant the CLI's person belongs to (the Casdoor organization whose `api-<tenant>` client it signs in at); empty = DEFAULT_TENANT.
    channel_cli_tenant: str = ""
    # Where the CLI keeps its sign-in (mode 600, in a mode 700 directory); empty = ~/.config/graph-agent-core/channel-session.json.
    channel_cli_session_file: str = ""
    # Telegram people (specs/020 FR-004/FR-005). Each Telegram user is a person `telegram-<id>` of ONE tenant, and the bot signs in as them with a
    # password it DERIVES from this secret (HMAC of the tenant and the id): it stores no per-person secret, a restart gives the same people, and a
    # leak of this value exposes only the Telegram people, never anyone else. Required in identity mode; the bot refuses to start without it.
    telegram_person_secret: str = ""
    telegram_tenant: str = ""  # empty = DEFAULT_TENANT
    # Off (the default): an operator adds a person (`make telegram-person TELEGRAM_ID=...`) and the bot holds no credential that can create one.
    # On: the bot creates the person on that user's first message, with the application credentials below. MEASURED on Casdoor 4.24.0 (specs/020
    # research R1): an application's client id and secret are an administrator's of its whole organization (they reset any person's password), so
    # switching this on puts a tenant-wide credential in the bot's environment. Use a dedicated tenant, or leave it off.
    telegram_auto_provision: bool = False
    telegram_provision_client_id: str = ""
    telegram_provision_client_secret: str = ""

    # What the Telegram channel adds on top of that (specs/021). TRANSPORT: `poll` long-polls getUpdates and needs no public address; `webhook` is
    # served at `telegram_webhook_url` (public HTTPS, ends in /telegram/webhook) and every request must carry `telegram_webhook_secret` in
    # X-Telegram-Bot-Api-Secret-Token (Telegram: 1-256 of A-Z a-z 0-9 _ -). The bot's own listener binds loopback unless told otherwise: TLS and the
    # public name belong to the reverse proxy.
    telegram_mode: Literal["poll", "webhook"] = "poll"
    telegram_webhook_url: str = ""
    telegram_webhook_secret: str = ""
    telegram_listen_host: str = "127.0.0.1"
    telegram_listen_port: int = Field(default=8081, ge=1024, le=65535)
    # Chats served at once (one chat's messages stay in order); a slow turn delays only its own chat.
    telegram_max_concurrent_chats: int = Field(default=8, ge=1, le=64)
    # On: a turn that needs approval shows Approve / Reject buttons and only the owner's tap resumes it. Off: the old behaviour, the worker declines.
    # Nothing but a tap approves (constitution Principle II); an approval nobody answers expires and is cancelled the next time the person writes.
    telegram_approvals: bool = True
    telegram_approval_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    # A reply grows in one message (edited as tokens arrive) instead of arriving at the end. Telegram's edit rate limits are not documented
    # where they could be read (specs/021 research), so the interval is a floor and a refused edit is ignored; the final text always lands.
    telegram_stream_replies: bool = True
    telegram_stream_edit_interval_seconds: float = Field(default=2.0, ge=0.5, le=30.0)
    # Account linking: `/login` sends the person to the authorization server's own page and binds their Telegram id to the account they sign in
    # as, instead of the bot signing in as a `telegram-<id>` person. `telegram_link_public_url` is the bot's public HTTPS base (the callback is
    # `<it>/telegram/link/callback`, registered at the tenant's client by scripts/tools/front_door_bootstrap.py); `telegram_link_key` is a Fernet key that
    # encrypts the refresh token kept per link (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
    telegram_linking: bool = False
    telegram_link_public_url: str = ""
    telegram_link_key: str = ""
    telegram_link_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)

    # Slack approvals (specs/030): a Slack app that asks a linked person to approve or reject a paused action with buttons. ONE process serves ONE workspace
    # (`slack_team_id`) and ONE tenant (`slack_tenant`, empty = DEFAULT_TENANT): a request from any other workspace is refused. Slack calls the bot's listener over
    # HTTPS and signs every request with `slack_signing_secret`; `slack_bot_token` (xoxb-) is what the bot posts with. Linking reuses the authorization server's own
    # login (as Telegram's): `slack_public_url` is the listener's public HTTPS base (callback `<it>/slack/link/callback`) and `slack_link_key` a Fernet key that seals
    # the refresh token kept per link. Needs AUTH_MODE=identity.
    slack_bot_token: str = ""
    slack_signing_secret: str = ""
    slack_team_id: str = ""
    slack_tenant: str = ""
    slack_public_url: str = ""
    slack_link_key: str = ""
    slack_link_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    slack_approval_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    slack_listen_host: str = "127.0.0.1"
    slack_listen_port: int = Field(default=8082, ge=1024, le=65535)

    # POST /ingest/upload's per-file cap, enforced before any MinIO write —
    # an unbounded upload is a memory/storage exhaustion vector.
    max_upload_size_mb: int = 25

    # POST /ingest/upload's per-REQUEST file-count cap, mirrored client-side
    # by the upload form. A UX/abuse guard on one HTTP request, distinct from
    # ingest_worker_max_concurrency — raising this doesn't add throughput,
    # just changes how many files one submission may batch.
    max_upload_files_per_request: int = 5

    # What one chat request may carry (`ChatRequest`, app/adapters/inbound/api/schemas.py). A body is parsed whole, copied into a Redis stream entry
    # and then into the checkpoint, so one large request cost memory in four places; the front door's own ceiling (deploy/shared/caddy/gateway.caddyfile) is the
    # outer bound and these are the reason a person is told which field was too large. A message of 32,000 characters is about 8,000 tokens, well
    # past a question; an image is a data URI, so 7,000,000 characters is about 5 MB of picture. The page attaches one image, so the default of 4 is
    # above it (PRODUCTION_REVIEW.md R14).
    chat_message_max_chars: int = Field(default=32000, ge=1)
    chat_max_images: int = Field(default=4, ge=0)
    chat_image_max_chars: int = Field(default=7_000_000, ge=1)

    # OpenSandbox MCP bridge (app/adapters/outbound/mcp/sandbox_tools.py, pattern 50) —
    # `--domain` passed to the `opensandbox-mcp` stdio bridge process
    # (mcp/client.py::load_remote_tools spawns it), i.e. the host:port
    # `opensandbox-server` listens on. Localhost:PORT since the bridge is
    # spawned by this process and always reaches the server via a published
    # port, not an in-network name.
    #
    # 8090, not OpenSandbox's packaged default of 8080 — this repo's own
    # open-webui already binds host port 8080. Before opensandbox_api_key
    # existed, a stray server failing to bind 8080 silently landed requests
    # on open-webui's uvicorn instead (same-shaped 405), indistinguishable
    # from a real error. `make sandbox-up` publishes this exact port.
    opensandbox_mcp_domain: str = "localhost:8090"

    # Who a PUBLISHED MCP server (app/adapters/inbound/mcp/server.py, ops_server.py) acts for — set by whoever
    # launches it (the `env` block of Claude Desktop's / Cursor's server entry, or this file for
    # `make mcp-serve`), never by a tool argument the connected model would fill in
    # (app/adapters/inbound/mcp/identity.py, GRAPH_PATTERNS.md pattern 21). Empty means the server refuses to start.
    # The operations server's data is not tenant-scoped, so it needs only the principal.
    mcp_tenant: str = ""
    mcp_principal: str = ""

    # The MCP gateway (app/adapters/inbound/mcp/gateway.py, specs/017): the two published servers over Streamable HTTP, for clients that are not a child
    # process of the person using them, with the identity taken from a verified OAuth 2.1 access token on EVERY request instead of
    # from the launcher's environment. The service is a resource server only; the tokens come from an authorization server it is
    # pointed at (Casdoor in deploy/dev/gateway.yml's `gateway` profile, any OIDC provider that signs RS256 would do).
    #
    # The origin clients reach the gateway at, no path: each server's resource URI (the audience a token must carry) is this plus
    # its path, e.g. https://mcp.localhost:8443/ecorp/mcp. It is also the only Host/Origin the gateway answers to (DNS-rebinding guard).
    mcp_gateway_public_url: str = "https://mcp.localhost:8443"
    # The authorization server's issuer EXACTLY as it appears in a token's `iss` (a public name, e.g. https://auth.localhost:8443),
    # and where to fetch its signing keys. They are two settings because inside Docker the keys are reached by an in-network name
    # (http://casdoor:8000/.well-known/jwks) while the issuer is the public one. Either empty means the gateway refuses to start.
    mcp_gateway_issuer: str = ""
    mcp_gateway_jwks_url: str = ""
    # Which claims name the tenant and the principal. Casdoor's `owner` is the organization (the tenant) and `sub` is a stable user id.
    mcp_gateway_tenant_claim: str = "owner"
    mcp_gateway_principal_claim: str = "sub"
    # Tenants (comma-separated; a Casdoor organization each) allowed on the operations server, whose metrics and incident log are the
    # deployment's, not a tenant's: any tenant's user could otherwise read them. Empty means nobody (fail closed).
    mcp_gateway_ops_tenants: str = ""
    # How long the signing keys are cached. A key the authorization server rotates is picked up on the next unknown `kid` regardless.
    mcp_gateway_jwks_cache_seconds: int = Field(default=300, ge=30)

    # The most text one remote MCP tool call (app/adapters/outbound/mcp/client.py) or one sandbox result (app/domains/shared/sandbox_session.py) may hand
    # the model; the middle of anything longer is replaced by a marker that says how much (app/core/output_limits.py, specs/009
    # A3). 20,000 is the page reader's own cap (app/adapters/outbound/crawl4ai/web_crawler.py), so no tool returns more than a crawled page can.
    mcp_tool_output_max_chars: int = Field(default=20_000, ge=200)

    # The longest `command`, `script`, `path` or file `content` the model may send a sandbox tool. A validation error names the
    # limit, so the model can shorten and retry; unbounded, one runaway generation becomes one runaway call.
    sandbox_arg_max_chars: int = Field(default=20_000, ge=100)

    # Bearer token `opensandbox-mcp` sends OpenSandbox's server
    # (sandbox_tools.py hands it over in the bridge's environment). deploy/dev/tools.yml's
    # opensandbox-server sets the same value via OPENSANDBOX_SERVER_API_KEY,
    # which overrides the TOML's `server.api_key`. Required: current
    # opensandbox-server releases refuse to start without one set — no
    # insecure fallback, unlike SLACK_WEBHOOK_URL, since an unauthenticated
    # sandbox executor is a meaningfully worse default.
    opensandbox_api_key: str = ""

    # crawl4ai's dockerized server (app/adapters/outbound/crawl4ai/web_crawler.py,
    # deploy/dev/tools.yml's default-profile `crawl4ai` service). 11235 is the
    # image's real listen port (not Crawl4aiDockerClient's stale
    # localhost:8000 constructor default).
    crawl4ai_server_url: str = "http://localhost:11235"

    # Bearer token for the crawl4ai server above. Required: crawl4ai 0.9.0+
    # is secure-by-default — without a matching token the server binds
    # loopback-only inside its container, so the published port just
    # connection-resets instead of a clear auth error.
    crawl4ai_api_token: str = ""

    # API key for serper.dev (a Google Search API), the backend of the `web_search` tool
    # (app/adapters/outbound/web/serper.py, app/domains/shared/web_search.py). Optional and OFF when empty, like Langfuse and the
    # Slack webhook: the core runs fully offline, and with no key the tool is still declared (the tool list
    # must not change between deploys, or a thread paused on an approval for it could not resume) but
    # answers that web search is not configured, without a network call. Every search spends one of the
    # account's credits, so this is a billed dependency, not a free one.
    serper_api_key: str = ""

    # How many results one `web_search` call hands the model, and asks Serper for. A ceiling on the third-party
    # text that enters the prompt (constitution Principle V/VI), not a quality knob: the model reads titles and
    # snippets, and the tool that follows up on one (fetch_external_reference and its siblings) reads the page.
    # 10 is Serper's own default page size; asking for more costs more credits per search.
    web_search_max_results: int = Field(default=5, ge=1, le=10)

    # OTel metrics export (app/platform/telemetry.py) — OTLP/HTTP base URL (no
    # /v1/metrics suffix; configure_telemetry appends it). Points at the
    # shared otel-collector in a real deployment; localhost:4318 matches
    # this file's usual "host talks to docker-compose service via published
    # port" pattern. Empty string disables telemetry export entirely
    # (configure_telemetry's own short-circuit) — tests/live/conftest.py
    # and tests/integration/test_worker_scaling.py both set this, since
    # their real uvicorn/agent_worker SUBPROCESSES genuinely enter
    # app/adapters/inbound/api/main.py's lifespan (unlike the fast test suite's in-process
    # ASGI client) with no otel-collector sidecar anywhere nearby to
    # receive anything — real CI noise, caught live: every ~15s for each
    # subprocess's entire lifetime, "Transient error ... Connection
    # refused ... retrying in Ns" cluttering every test-live log, pure
    # guaranteed-to-fail overhead competing for CPU in an already
    # CPU-constrained environment (this fixture's Ollama container is
    # itself CPU-only — see that module's own REQUEST_TIMEOUT_SECONDS
    # comment).
    otel_exporter_otlp_endpoint: str = "http://localhost:4318"
    # The share of requests whose spans are exported (app/core/spans.py, RUNTIME_PATTERNS.md 113), decided once at the request and carried to the
    # worker. Every request has a `trace_id` on its log lines whatever this says. Lower it under heavy traffic; 0 exports none.
    otel_traces_sample_ratio: float = Field(default=1.0, ge=0, le=1)

    # Continuous profiling (app/platform/profiling.py): the base URL of a Pyroscope server, e.g. http://localhost:4040. Blank (the default) is off
    # and the SDK is never imported, so a process without a profiler behaves exactly as before.
    pyroscope_server_address: str = ""
    # Samples per second per process. 100 is the SDK's own default; lower it to trade resolution for overhead.
    pyroscope_sample_rate: int = Field(default=100, ge=1, le=1000)


settings = Settings()

# Backward-compatible module-level constants.
OPENAI_API_BASE = settings.openai_api_base
OPENAI_API_KEY = settings.openai_api_key
CHAT_MODEL = settings.chat_model
EMBED_MODEL = settings.embed_model
EMBED_QUERY_PREFIX = settings.embed_query_prefix
EMBED_DOCUMENT_PREFIX = settings.embed_document_prefix
EMBED_MODEL_REVISION = settings.embed_model_revision
EMBED_IDENTITY_CACHE_SECONDS = settings.embed_identity_cache_seconds
MODEL_RESOLVE_TTL_SECONDS = settings.model_resolve_ttl_seconds
QDRANT_URL = settings.qdrant_url
COLLECTION = settings.collection
DEFAULT_TENANT = settings.default_tenant
LANGFUSE_HOST = settings.langfuse_host
LANGFUSE_PUBLIC_KEY = settings.langfuse_public_key
LANGFUSE_SECRET_KEY = settings.langfuse_secret_key
LANGFUSE_SHUTDOWN_TIMEOUT_SECONDS = settings.langfuse_shutdown_timeout_seconds
CHECKPOINTER_DATABASE_URL = settings.checkpointer_database_url
SPARSE_MODEL = settings.sparse_model
ML_SERVICE_URL = settings.ml_service_url
MEDIUM_CHAT_MODEL = settings.medium_chat_model
STRONG_CHAT_MODEL = settings.strong_chat_model
ROUTER_MODE = settings.router_mode
ROUTER_MAX_TIER = settings.router_max_tier
ROUTER_LABELS = settings.router_labels
ROUTER_LONG_PROMPT_CHARS = settings.router_long_prompt_chars
ROUTER_TIMEOUT_SECONDS = settings.router_timeout_seconds
HYBRID_PREFETCH_LIMIT = settings.hybrid_prefetch_limit
RERANK_TOP_K = settings.rerank_top_k
DOMAINS_DIR = settings.domains_dir
SKILLS_COLLECTION = settings.skills_collection
SKILLS_SEARCH_TOP_K = settings.skills_search_top_k
APPDATA_DATABASE_URL = settings.appdata_database_url
REDIS_URL = settings.redis_url
SEMANTIC_CACHE_REDIS_URL = settings.semantic_cache_redis_url or settings.redis_url
SEMANTIC_CACHE_SIMILARITY_THRESHOLD = settings.semantic_cache_similarity_threshold
SEMANTIC_CACHE_ENABLED = settings.semantic_cache_enabled
SEMANTIC_CACHE_THREADS_ENABLED = settings.semantic_cache_threads_enabled
SEMANTIC_CACHE_MIN_QUESTION_CHARS = settings.semantic_cache_min_question_chars
FOLLOWUPS_ENABLED = settings.followups_enabled
ANSWER_SAMPLE_SIZE = settings.answer_sample_size
ANSWER_SAMPLE_TENANTS = tuple(t.strip() for t in settings.answer_sample_tenants.split(",") if t.strip())
STALE_TOOL_RESULT_MAX_CHARS = settings.stale_tool_result_max_chars
OUTPUT_CHECKS_OFF_ON_ROUTED_TIERS = settings.output_checks_off_on_routed_tiers
CONTEXT_GAP_REASK_ENABLED = settings.context_gap_reask_enabled
AUTO_APPROVE_TOOLS = frozenset(t.strip() for t in settings.auto_approve_tools.split(",") if t.strip())
MAX_AUTO_APPROVALS_PER_TURN = settings.max_auto_approvals_per_turn
SEMANTIC_CACHE_TTL_SECONDS = settings.semantic_cache_ttl_seconds
MEMORY_RETENTION_DAYS = settings.memory_retention_days
CONTEXT_WINDOW_TOKENS = settings.context_window_tokens
HISTORY_TOKEN_CEILING = settings.history_token_ceiling
HISTORY_TOKEN_FLOOR = settings.history_token_floor
MAX_TOKENS_PER_TURN = settings.max_tokens_per_turn
MAX_COST_USD_PER_TURN = settings.max_cost_usd_per_turn
MAX_SUBAGENT_COST_USD_PER_RUN = settings.max_subagent_cost_usd_per_run
MAX_COST_USD_PER_TENANT_PER_DAY = settings.max_cost_usd_per_tenant_per_day
MAX_COST_USD_PER_TENANT_PER_MONTH = settings.max_cost_usd_per_tenant_per_month
MAX_COST_USD_PER_PRINCIPAL_PER_DAY = settings.max_cost_usd_per_principal_per_day
MAX_COST_USD_PER_PRINCIPAL_PER_MONTH = settings.max_cost_usd_per_principal_per_month
PRICING_REFRESH_SECONDS = settings.pricing_refresh_seconds
UNPRICED_MODEL_POLICY = settings.unpriced_model_policy
USAGE_EVENT_RETENTION_DAYS = settings.usage_event_retention_days
CHECKPOINT_RETENTION_DAYS = settings.checkpoint_retention_days
BUDGET_CHECK_FAILURE_POLICY = settings.budget_check_failure_policy
USAGE_RECONCILE_TOLERANCE_USD = settings.usage_reconcile_tolerance_usd
USAGE_RECONCILE_TOLERANCE_PCT = settings.usage_reconcile_tolerance_pct
USAGE_RECONCILE_SETTLE_SECONDS = settings.usage_reconcile_settle_seconds
USAGE_RECONCILE_LOOKBACK_DAYS = settings.usage_reconcile_lookback_days
USAGE_RECONCILE_INTERVAL_SECONDS = settings.usage_reconcile_interval_seconds
USAGE_RECONCILE_GATEWAY_MAX_PAGES = settings.usage_reconcile_gateway_max_pages
BUDGET_POLICY_REFRESH_SECONDS = settings.budget_policy_refresh_seconds
REQUEST_TIMEOUT_SECONDS = settings.request_timeout_seconds
LLM_READ_TIMEOUT_SECONDS = settings.effective_llm_read_timeout_seconds
ROUTED_LLM_READ_TIMEOUT_SECONDS = settings.effective_routed_llm_read_timeout_seconds
LLM_SDK_MAX_RETRIES = settings.llm_sdk_max_retries
SUBAGENT_TIMEOUT_SECONDS = settings.subagent_timeout_seconds
TELEGRAM_BOT_TOKEN = settings.telegram_bot_token
AGENT_DOMAIN = settings.agent_domain
AGENT_WORKER_DOMAINS = settings.agent_worker_domains
PROMETHEUS_URL = settings.prometheus_url
SLACK_WEBHOOK_URL = settings.slack_webhook_url
CONNECTORS_ADMINS = frozenset(p.strip() for p in settings.connectors_admins.split(",") if p.strip())
MAX_CONNECTORS_PER_TENANT = settings.max_connectors_per_tenant
PUBLIC_WEB_URL = settings.public_web_url
MINIO_ENDPOINT = settings.minio_endpoint
MINIO_ACCESS_KEY = settings.minio_access_key
MINIO_SECRET_KEY = settings.minio_secret_key
MINIO_BUCKET = settings.minio_bucket
MINIO_SECURE = settings.minio_secure
CHAT_SUBMIT_DEDUP_TTL_SECONDS = settings.chat_submit_dedup_ttl_seconds
CHAT_APPROVALS_SCAN_LIMIT = settings.chat_approvals_scan_limit
CHAT_FIRST_RESPONSE_DEADLINE_SECONDS = settings.chat_first_response_deadline_seconds
SSE_KEEPALIVE_SECONDS = settings.sse_keepalive_seconds
HINTS_ENABLED = settings.hints_enabled
HINTS_MAX_PER_PERSON = settings.hints_max_per_person
HINTS_MAX_AGE_SECONDS = settings.hints_max_age_seconds
HINTS_KEEPALIVE_SECONDS = settings.hints_keepalive_seconds
HINTS_QUEUE_SIZE = settings.hints_queue_size
INGEST_FIRST_RESPONSE_DEADLINE_SECONDS = settings.ingest_first_response_deadline_seconds
AGENT_WORKER_MAX_CONCURRENCY = settings.agent_worker_max_concurrency
CHECKPOINTER_POOL_MAX_SIZE = settings.checkpointer_pool_max_size
APPDATA_POOL_MAX_SIZE = settings.appdata_pool_max_size
PYROSCOPE_SERVER_ADDRESS = settings.pyroscope_server_address
PYROSCOPE_SAMPLE_RATE = settings.pyroscope_sample_rate
INGEST_WORKER_MAX_CONCURRENCY = settings.ingest_worker_max_concurrency
WORKER_RECLAIM_INTERVAL_SECONDS = settings.worker_reclaim_interval_seconds
REQUESTS_STREAM_MAX_AGE_SECONDS = settings.requests_stream_max_age_seconds
AGENT_WORKER_RECLAIM_IDLE_SECONDS = settings.agent_worker_reclaim_idle_seconds
INGEST_WORKER_RECLAIM_IDLE_SECONDS = settings.ingest_worker_reclaim_idle_seconds
MAX_AUTO_RECLAIM_RETRIES = settings.max_auto_reclaim_retries
UNATTENDED_MAX_DECLINE_ROUNDS = settings.unattended_max_decline_rounds
REDIS_MAX_CONNECTIONS = settings.redis_max_connections
CORS_ALLOWED_ORIGINS = settings.cors_allowed_origins
MAX_UPLOAD_SIZE_MB = settings.max_upload_size_mb
MAX_UPLOAD_FILES_PER_REQUEST = settings.max_upload_files_per_request
CHAT_MESSAGE_MAX_CHARS = settings.chat_message_max_chars
CHAT_MAX_IMAGES = settings.chat_max_images
CHAT_IMAGE_MAX_CHARS = settings.chat_image_max_chars
OPENSANDBOX_MCP_DOMAIN = settings.opensandbox_mcp_domain
OPENSANDBOX_API_KEY = settings.opensandbox_api_key
MCP_TOOL_OUTPUT_MAX_CHARS = settings.mcp_tool_output_max_chars
SANDBOX_ARG_MAX_CHARS = settings.sandbox_arg_max_chars
SANDBOX_IMAGE = settings.sandbox_image
SANDBOX_TTL_SECONDS = settings.sandbox_ttl_seconds
CRAWL4AI_SERVER_URL = settings.crawl4ai_server_url
CRAWL4AI_API_TOKEN = settings.crawl4ai_api_token
SERPER_API_KEY = settings.serper_api_key
GMAIL_CLIENT_SECRET = settings.gmail_client_secret
GMAIL_REFRESH_TOKEN = settings.gmail_refresh_token
MAIL_WATCH_PASSWORD = settings.mail_watch_password
WEB_SEARCH_MAX_RESULTS = settings.web_search_max_results
OTEL_EXPORTER_OTLP_ENDPOINT = settings.otel_exporter_otlp_endpoint
OTEL_TRACES_SAMPLE_RATIO = settings.otel_traces_sample_ratio
