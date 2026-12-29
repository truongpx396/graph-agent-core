"""The graph's state schema and the numbers that bound a turn.

A leaf module: it imports nothing from the rest of `app/agent`, so every node,
router and builder can depend on it without a cycle.

- `State` — everything the graph carries between nodes and across turns, and
  `concat_or_reset`, the one custom reducer behind it.
- `STATE_SCHEMA_VERSION` — bumped only on a genuinely incompatible `State` or
  topology change (see its comment).
- The safety budgets (iterations, tokens, tool calls per turn, history size,
  repeat and retry limits) that `graph_edge_route_after_agent`, `check_output` and the
  compaction node enforce, and the smaller ones a nested subagent run is held
  to. Their reasoning lives in the comments next to each, and in
  GRAPH_PATTERNS.md patterns 10, 13, 34, 35 and 41.
"""
from typing import Annotated, Any, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from app.core.config import (  # budgets tuned in Settings and read from here like the others
    HISTORY_TOKEN_CEILING as HISTORY_TOKEN_CEILING,
)
from app.core.config import (
    HISTORY_TOKEN_FLOOR as HISTORY_TOKEN_FLOOR,
)
from app.core.config import (
    MAX_TOKENS_PER_TURN as MAX_TOKENS_PER_TURN,
)
from app.core.security import SecurityCtx

# Safety budget: LLM calls per turn (validate_input resets it). Was 10; qualifying a lead takes 7 to 9, and on the medium model 2 of 6 such turns ran out
# after their writes and apologised.
MAX_ITERATIONS = 15
MIN_ANSWER_LENGTH = 10
MAX_TOOL_CALLS_PER_TURN = 5  # safety budget: simultaneous tool calls from one LLM turn
MAX_HISTORY_SUMMARY_CHARS = 4000  # (AR-015a) the CUMULATIVE history_summary
# must stay bounded too, or the "compacted" summary becomes the next
# unbounded input. Exceeding it is a named terminal state
# (context_window_exceeded), not silent truncation — see graph_edge_route_after_compact_history.
MAX_REPEATED_ACTIONS = 3  # consecutive IDENTICAL tool-call batches before
# ending as no_progress — bounds convergence, not just repetition, and
# fires independently of (usually before) MAX_ITERATIONS — see graph_edge_route_after_agent.
MAX_CONSECUTIVE_SAME_RETRY_REASON = 2  # check_output's own convergence
# The one retry reason a node other than check_output's family reads: `agent` adds a line to the question while it is the reason (pattern 105).
CONTEXT_GAP_REASON = "context_gap"
# check, mirroring MAX_REPEATED_ACTIONS but for the retry_output loop.
# Live bug: a turn stuck on the SAME rejection reason burned 6 retry
# rounds (~18k tokens) before MAX_TOKENS_PER_TURN cut it off, landing on
# the same fallback it could've reached after 2. `2` = one
# self-correction attempt per distinct reason; deliberately does NOT reset
# on a DIFFERENT reason (that's slow progress through distinct issues, not
# a stuck loop) — see graph_edge_route_after_check_output/retry_exhausted.

# Budgets for a NESTED subagent run (app/agent/tools/run_subagent_domain.py::make_domain_subagent_tool,
# pattern 46) — separate from the constants above; a subagent's own
# graph_edge_route_after_agent is bound to THESE via functools.partial, independent of
# the parent turn's remaining budget. Hardcoded (not Settings-backed) as a
# loop safety net, unlike MAX_SUBAGENT_COST_USD_PER_RUN
# (app/core/config.py, IS Settings-backed — a $ policy knob, not a safety net).
MAX_SUBAGENT_ITERATIONS = 6
# Cumulative across the run's own calls. 4,000 was passed by a specialist's second call (measured runs used 1,400 to 5,400 tokens in two or three
# calls), so a second round of tools was refused. The cost ceiling above bounds what the work costs.
MAX_SUBAGENT_TOKENS_PER_RUN = 12_000


# Bump only on a genuinely incompatible State/topology change (a renamed/
# removed State key, or a removed/reordered node a *paused* thread might
# resume into) — an ordinary change (new node appended, prompt/timeout
# tweak) leaves this unchanged deliberately. Meaningful only with a durable
# checkpointer (app/agent/runtime/core.py's AsyncPostgresSaver) — MemorySaver
# never survives a restart, so there's never a stale checkpoint to compare
# against.
STATE_SCHEMA_VERSION = 1


def concat_or_reset(current: list[Any] | None, update: list[Any] | None) -> list[Any]:
    """Reducer for `State.subagent_spend` and `State.turn_usage`: list-concatenate, or reset on `None`.

    Why not plain `operator.add`: ToolNode runs a turn's tool calls
    CONCURRENTLY, so several `run_subagent` calls each append one entry via
    `Command(update=...)`, and a concatenating reducer is what makes that
    race-free. But a concatenating reducer also makes "reset to []" a no-op —
    `validate_input` writing `[]` just adds nothing — so every earlier turn's
    delegated spend silently kept counting toward later turns' token/cost
    ceilings (a bug reproduced before this reducer existed, and one the old
    unit test could not see because it asserted `validate_input`'s RETURN
    value, not the state the reducer produced from it). `None` is the
    explicit reset marker: it is what `validate_input` writes, and it is
    never stored (the reducer returns a list). No `Overwrite` exists in the
    pinned langgraph, hence this.
    """
    if update is None:
        return []
    return list(current or []) + list(update)


class State(TypedDict):
    """Richer state: track messages, context, and flow control."""

    messages: Annotated[list[BaseMessage], add_messages]
    context: str  # Enriched context from search (set by retrieve_context).
    iterations: int  # Track how many agent loops we've done *this turn*.
    total_tokens: int  # Cumulative token usage *this turn* (see agent()).
    budget_tokens: int  # What MAX_TOKENS_PER_TURN has counted this turn (`context_tokens.tokens_against_budget`): total_tokens without the re-sent history.
    last_input_tokens: int  # The prompt size of this turn's last model call, which the next call's growth is measured from. Both reset by validate_input.
    context_overhead: dict[str, int]  # Set by `agent`: estimated tokens of the system prompt and tool schemas its call carried, for the context meter.
    # No STATE_SCHEMA_VERSION bump for the three: a checkpoint without them resumes at zero, and its overhead reads as unknown.
    total_cost_usd: float  # Cumulative $ cost *this turn*, priced per call from
    # the model's LiteLLM prices (app/agent/cost/pricing.py) — graph_edge_route_after_agent enforces
    # MAX_COST_USD_PER_TURN against this
    # (GRAPH_PATTERNS.md patterns 26 and 35).
    subagent_spend: Annotated[list[tuple[int, float]], concat_or_reset]  # One
    # (tokens, cost_usd) entry per completed run_subagent call this turn,
    # appended via Command(update=...) from app/agent/tools/run_subagent.py's run_subagent. The
    # only other reducer field besides `messages`: ToolNode runs multiple
    # tool calls from one AI turn CONCURRENTLY (pattern 9), so concurrent
    # run_subagent calls must list-concat safely rather than race a
    # read-modify-write like total_tokens/total_cost_usd do (safe there
    # only because `agent` never runs concurrently with itself). Summed
    # into graph_edge_route_after_agent's MAX_TOKENS_PER_TURN/MAX_COST_USD_PER_TURN
    # checks on top of total_tokens/total_cost_usd (pattern 46's disclosed
    # gap), without touching MAX_SUBAGENT_*'s own separate per-run ceiling.
    # Reset every turn by validate_input (it writes `None`, which
    # `concat_or_reset` turns into []), same as total_tokens/
    # total_cost_usd — unlike history_summary, must NOT accumulate turn over turn.
    turn_usage: Annotated[list[dict[str, Any]], concat_or_reset]  # One entry per model
    # call this turn (`metering.MeteredCall.usage_entry`), subagents' included: what the `usage` event is
    # summed from (specs/025). Appended by every node that calls a model (some run in parallel, hence the
    # reducer); reset by validate_input, so it covers the turn across an approval pause. Nothing routes on
    # it. No STATE_SCHEMA_VERSION bump: a checkpoint without the key resumes with an empty list.
    require_approval: bool  # Opt-in: gate tool calls behind human_approval.
    read_only: bool  # Opt-in: the model is offered only tools that read (pattern 122). Set by every new turn's input, so it covers a pause and
    # its resume; absent in an older checkpoint means False. No STATE_SCHEMA_VERSION bump.
    # Autonomous mode (pattern 134). No STATE_SCHEMA_VERSION bump: a checkpoint without these asks a person, as before.
    autonomous_message_id: str | None  # The id of the question a person asked in autonomous mode; written by every new turn's input.
    auto_approved_calls: list[str]  # The ids of `agent`'s last calls that human_approval approves itself. Written with them, never recomputed.
    auto_approval_count: int  # Writes approved that way this turn; reset by validate_input.
    reached_outside: bool  # The conversation has made an `outward` call. Never cleared.
    # Set by `agent` beside its calls: call id -> the connected account (AccountRef.as_record) each connected-app write will use, shown on the
    # card and checked by the tool (specs/038, app/agent/graph/app_accounts.py). No STATE_SCHEMA_VERSION bump: a checkpoint without it has no
    # connected-app call, and a write with no record is refused, never run on an account nobody saw.
    app_accounts: dict[str, dict[str, str | None]]
    # Beside it: call id -> the refusal of each connected-app write that could not run (no account, or arguments its tool refuses). Its batch goes to `tool_batch_guard`, not to a person
    # (TOOL_PATTERNS.md 215). No STATE_SCHEMA_VERSION bump: a pause from before this key still shows "none connected" and runs nothing.
    app_refusals: dict[str, str]
    approved: bool  # Set by human_approval; read by graph_edge_route_after_human_approval. Reset
    # every turn by validate_input (it is not re-run on a resume, so a pause's
    # own decision is never cleared out from under it).
    cancelled: bool  # Set by human_approval on a cancel decision; read by
    # graph_edge_route_after_human_approval to end the run outright (GRAPH_PATTERNS.md pattern 36).
    run_id: str  # Per-turn correlation id for node lifecycle logs (see
    # validate_input, instrumented) — regenerated every turn, same reset
    # point as iterations/total_tokens.
    graph_version: str  # Build that wrote this checkpoint — see _graph_version.
    state_schema_version: int  # See STATE_SCHEMA_VERSION / resumability_error.
    ctx: SecurityCtx | None  # Stamped ONCE by validate_input from
    # config["configurable"]["ctx"] (the trusted boundary) — read-only
    # from here on; no other node may write this key. See
    # app/core/security.py's SecurityCtx and graph_edge_route_after_validate_input's
    # fail-closed check.
    citations: list[dict[str, Any]]  # Every numbered [n] source the turn offered, used or
    # not: set by retrieve_context's pre-fetch (app/agent/tools/builtin.py::gather_context)
    # and added to by the tools node for what a search found (graph/tool_sources.py, 130).
    used_citations: list[dict[str, Any]]  # Set by check_output — `citations` filtered
    # down to the markers that actually appear in the final answer text
    # (GRAPH_PATTERNS.md pattern 20). What the streamed `citations` SSE event carries.
    ungrounded_claims_count: int  # Set by check_output — [n] markers the
    # answer used that don't match any real citation (GRAPH_PATTERNS.md pattern 39).
    output_findings: dict[str, Any]  # Set by check_output — every output check that fired on
    # this round's answer, `{code: detail}` in priority order (an empty dict when it passed).
    # The detail is what that check's feedback needs: the offending citation markers for
    # "uncited", the skipped tool's NAME for "skipped_tool" and "skipped_step", `True` otherwise.
    # Replaces what used to be one State flag per check. The checks, their priority, feedback
    # and fallback text are the registry in graph/output_checks.py. Reset every turn.
    last_retry_reason: str | None  # Set by check_output — short code
    # naming this round's rejection reason (the first key of `output_findings`:
    # "leaked_prompt"/"too_short"/"fabricated"/"call_as_text"/"skipped_tool"/"skipped_step"/
    # "context_gap"/"deferred"/"uncited", in graph/output_checks.py's priority order), or None. Compared against the
    # PRIOR round's value by check_output to compute
    # retry_reason_repeat_count below — never reset mid-turn elsewhere.
    retry_reason_repeat_count: int  # Set by check_output — consecutive
    # rounds THIS SAME reason has fired (1 on first occurrence, reset to 1
    # on a different reason). Read by graph_edge_route_after_check_output to give up
    # (routing to retry_exhausted) once MAX_CONSECUTIVE_SAME_RETRY_REASON is hit.
    cache_hit: bool  # Set by check_semantic_cache — read by
    # write_semantic_cache to skip a redundant re-embed+write on a turn that
    # was already served from cache (GRAPH_PATTERNS.md pattern 22).
    cache_lookup: str | None  # Set by check_semantic_cache, for the trace only (nothing routes on it): "hit", "miss" (a degraded lookup
    # reads "miss" here; the counter has it as outcome=error) or "skipped_<reason>" (a later question the cache must not answer: later_turns_off, no_thread, too_short,
    # points_back; the reasons are `agent_semantic_cache_skipped_total`'s). None = the cache is off or the node has not run. Reset by
    # validate_input. Without it a skipped lookup and a real miss both left `{}` in the node's trace output (pattern 22).
    cache_write: str | None  # Same, set by write_semantic_cache: "stored" (handed to the cache; the adapter swallows a failed write and counts it as
    # outcome=error) or "skipped_<reason>" (the lookup's reasons, and ungrounded, acted, read_only). None = nothing was decided (a cache hit, or the cache is off).
    # No STATE_SCHEMA_VERSION bump for the two: a checkpoint without them reads None.
    moderation_blocked: bool  # Set by moderate_input — read by
    # graph_edge_route_after_moderate_input (GRAPH_PATTERNS.md pattern 25).
    model_route: str | None  # Set by route_model ONLY (specs/014, specs/015, pattern 68): the gateway alias that answers this turn
    # (CHAT_MODEL, MEDIUM_CHAT_MODEL or STRONG_CHAT_MODEL). `None` = no decision, the default model. Reset to None by validate_input
    # each new turn (never on a resume, which skips it, so an approval pause keeps its route and /v1/decide is not asked twice).
    # No STATE_SCHEMA_VERSION bump: a checkpoint without the key, or with the tier name it used to hold ("local", "medium",
    # "strong"), is no configured alias and resumes on the default model; so does an older build reading an alias.
    followups: list[str]  # Set by suggest_followups — 2-3 follow-up
    # questions derived from a grounded answer, or [] when the answer had
    # no citations to derive them from (GRAPH_PATTERNS.md pattern 27).
    history_summary: str  # Set by compact_history — cumulative summary of
    # what _messages_to_trim has discarded, across the WHOLE thread's
    # lifetime. NOT reset per-turn (unlike citations/followups) — it
    # accumulates like the checkpointed message list itself. agent() sends it as
    # text ahead of the turn's question (patterns 41 and 79).
    context_anchor_index: int | None  # Set by retrieve_context, alongside
    # `context` — the index, in THAT MOMENT's state["messages"], of the
    # human message that opened this turn. Only appends happen after this
    # point for the rest of the turn, so the index stays valid throughout
    # the agent<->tools/check_output<->retry_output loop. agent() finds the
    # question here on every call and puts history_summary/context on it
    # (`messages.with_turn_notes`, pattern 79), rather than on whatever is
    # last now. `None` = unset: validate_input resets it (and `context`)
    # every turn, so a turn that never reaches retrieve_context — a
    # semantic-cache hit that then fails check_output — can't put the
    # PREVIOUS turn's context on the previous turn's question. agent() falls
    # back to the last message the person sent when it is missing.


# The compiled graph as every layer names it. LangGraph 0.6 made the class generic over state, context, input and output.
AgentGraph = CompiledStateGraph[State, Any, Any, Any]
