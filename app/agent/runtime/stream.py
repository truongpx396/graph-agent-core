"""Production streaming path: per-turn metrics/timeout helpers, multimodal content assembly
(`_build_human_content`), Langfuse trace open (`_open_trace`, `_turn_trace`), the `astream_events` translation
core (`_run_graph_stream`), and the public entry points (`astream_events_turn`,
`astream_events_turn_unattended`, `astream_events_resume`, `astream_events_continue_turn`, `cancel_run`,
`get_session_messages`, `get_pending_approval`). Split out of `app/agent/runtime/core.py` (see its docstring).

It reads `init_graph_async`/`upsert_session`/`allowance_refusal`/`RECURSION_LIMIT` as `runtime_module.X`, not
bare imports: tests `monkeypatch.setattr` them onto the live `app.agent.runtime.core` module, and a bare
imported name would bind the original at import time and silently ignore the patch. Applied uniformly, even to
names nothing patches today, to avoid a per-name judgment call later.

`_open_trace` stays a bare reference: it and its caller `_turn_trace` (the context manager the three streaming
entry points open their trace through) live in this file, so it already resolves dynamically against this
module's globals. Tests patch `app.agent.runtime.stream._open_trace` directly.
"""
import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterator
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from typing import Any, TypeAlias

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from app.agent.graph.autonomy import may_ask_for_autonomy
from app.agent.graph.hitl import (
    CANCEL_SENTINEL,
    PAUSE_FACTS,
    paused_approval_async,
    resumability_error_async,
)
from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.agent.graph.state import AgentGraph
from app.agent.graph.stream_events import STREAM_EVENT
from app.agent.graph.tool_display import bounded
from app.agent.runtime import cancelled_turn, hints
from app.agent.runtime import core as runtime_module
from app.agent.runtime.check_scores import CheckScores
from app.agent.runtime.held_answer import HeldAnswer
from app.agent.runtime.trails import TurnTrail, keep_trail
from app.agent.runtime.transcript import (
    answer_id,
    first_trace_id,
    text_content,
    visible_messages,
)
from app.agent.runtime.unanswered import note_turn
from app.agent.runtime.usage import usage_event
from app.core import gateway, llm_tracing, log_context, metrics, spans
from app.core.config import (
    REQUEST_TIMEOUT_SECONDS,
    UNATTENDED_MAX_DECLINE_ROUNDS,
)
from app.core.errors import (
    ErrorCode,
    ErrorEnvelope,
    TurnCancelledError,
    error_origin,
    internal_error_envelope,
)
from app.core.security import SecurityCtx
from app.core.session_access import may_answer
from app.core.system_runs import THREAD_PREFIX, describe_start, parse_first_message

logger = logging.getLogger(__name__)

try:
    from langfuse.callback import CallbackHandler
except Exception:  # noqa: BLE001 - Langfuse optional if keys unset
    CallbackHandler = None


# How long an unfinished turn waits for its last checkpoint before giving up on
# accounting for it. A turn ends on this path BECAUSE something was slow or
# broken, so the read is bounded: better an unrecorded turn than a terminal event
# held up behind the same outage.
UNFINISHED_TURN_STATE_READ_TIMEOUT_SECONDS = 2.0


# Polled once per event by a turn the HTTP caller may cancel (`agent_worker.py` wires it to a Redis flag); True stops the turn.
CancelCheck: TypeAlias = Callable[[], Awaitable[bool]]


async def _record_turn_metrics(
    elapsed: float,
    outcome: str,
    state: dict[str, Any] | None = None,
    *,
    observe_iterations: bool = True,
) -> None:
    """Counts a turn: its outcome, latency, iterations and tokens. It records no SPEND: the money is in the usage events,
    written as each model call returned (app/agent/cost/metering.py), which is what the dollar caps sum. It used to also write
    the turn's `usage_ledger` row from `state` here; that row is retired (specs/010 T030c2), and with it the reason this
    needed the tenant and the thread."""
    metrics.agent_requests_total.labels(outcome=outcome).inc()
    metrics.agent_latency_seconds.observe(elapsed)
    if state is not None:
        # `agent_iterations` means "how many round trips a TURN takes" (the
        # overview dashboard), so an unfinished turn leaves it alone.
        if observe_iterations:
            metrics.agent_iterations.observe(state.get("iterations", 0))
        total_tokens = state.get("total_tokens", 0)
        if total_tokens:
            metrics.agent_tokens_total.inc(total_tokens)


async def _record_unfinished_turn(graph: AgentGraph, cfg: RunnableConfig, start: float, outcome: str) -> None:
    """Records a turn that ended by timeout, error or cancellation: the outcome and latency always, and the
    tokens it had already spent when its last checkpoint holds any (`agent_tokens_total`).

    These branches used to pass no state, assuming "total_tokens == 0 anyway". They don't: completed steps are
    in the checkpoint, and turns that run to the timeout are the ones most likely to have spent a lot (spec
    008, B17). The money no longer depends on this, since each call's usage event is written when the call
    returns, so the dollar caps already count a turn that timed out, was cancelled or paused. What remains is
    the tokens metric; tokens of a call cut off mid-flight never reached a checkpoint and are not counted.

    Never raises and never waits long: it runs while a turn is already failing and must not make that worse or
    delay the terminal event.
    """
    values = None
    try:
        snapshot = await asyncio.wait_for(
            graph.aget_state(cfg), timeout=UNFINISHED_TURN_STATE_READ_TIMEOUT_SECONDS
        )
        values = dict(snapshot.values) if snapshot is not None and snapshot.values else None
    except Exception as exc:  # noqa: BLE001 - accounting must not worsen a turn that is already failing
        logger.warning("unfinished_turn_state_read_failed", extra={"error_class": type(exc).__name__})
    try:
        await _record_turn_metrics(time.monotonic() - start, outcome, values, observe_iterations=False)
    except Exception as exc:  # noqa: BLE001 - same: the turn's terminal event comes first
        logger.warning("unfinished_turn_record_failed", extra={"error_class": type(exc).__name__})


def _turn_outcome(state: dict[str, Any]) -> str:
    # A semantic-cache hit is an answer served, not a refusal: it goes straight to check_output
    # and never reaches `agent`, so `iterations` stays 0 for it too.
    if state.get("cache_hit"):
        return "success"
    # validate_input resets iterations to 0 every turn; it only stays 0 if
    # the turn never reached `agent` at all, i.e. the reject_input path.
    return "rejected" if state.get("iterations", 0) == 0 else "success"


# How often a turn asks whether it was cancelled: at most this often, not once per event. The check is a Redis GET and a 500-token answer is 500 events, so asking
# every time was 500 round trips awaited one after another on the model's own stream. A stop takes effect within this long, at an event boundary, as before
# (PRODUCTION_REVIEW.md R08, step 1).
_CANCEL_POLL_INTERVAL_SECONDS = 0.25


async def _iterate_with_timeout(aiter: AsyncIterator[Any], timeout_seconds: float, cancel_check: CancelCheck | None = None) -> AsyncGenerator[Any, None]:
    """Wrap an async iterator so the whole run aborts once total wall-clock
    time exceeds `timeout_seconds` (enforces REQUEST_TIMEOUT_SECONDS).
    Raises TimeoutError on the next pending event; callers already wrap
    this loop in a generic `except Exception` for Langfuse error-marking.

    `cancel_check` (optional, `Callable[[], Awaitable[bool]]`) is polled
    before waiting on an event, at most once per `_CANCEL_POLL_INTERVAL_SECONDS`
    and always before the first event; if it returns
    True, raises `TurnCancelledError`. Cancellation only takes effect at the
    next event boundary, not mid-flight on an already-running tool/model
    call. Wired by `app/adapters/inbound/workers/agent_worker.py` to a Redis cancel flag
    (`POST /chat/cancel` → `streams.py::is_cancelled`); other callers pass
    nothing and keep timeout-only behavior.
    """
    aiter = aiter.__aiter__()
    deadline = time.monotonic() + timeout_seconds
    last_checked: float | None = None  # None until the first check: the first iteration always asks
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Request exceeded {timeout_seconds}s timeout")
        if cancel_check is not None:
            now = time.monotonic()
            if last_checked is None or now - last_checked >= _CANCEL_POLL_INTERVAL_SECONDS:
                last_checked = now
                if await cancel_check():
                    raise TurnCancelledError()
        try:
            yield await asyncio.wait_for(aiter.__anext__(), timeout=remaining)
        except StopAsyncIteration:
            return


def _build_human_content(text: str, images: list[str] | None) -> str | list[str | dict[str, Any]]:
    """Plain `str` when there's no image, so a text-only turn is
    byte-identical to before this feature existed. With images, returns
    the multimodal `[{"type": "text", ...}, {"type": "image_url", ...}]`
    shape (pattern 44).

    `images` are data URIs or plain URLs; this app never fetches/decodes
    them or checks vision capability up front — that's on whatever model
    backs `CHAT_MODEL`.
    """
    if not images:
        return text
    parts: list[str | dict[str, Any]] = [{"type": "text", "text": text}]
    parts.extend({"type": "image_url", "image_url": {"url": img}} for img in images)
    return parts


# ---------------------------------------------------------------------------
# Production streaming via astream_events (v2)
# ---------------------------------------------------------------------------
# astream_events emits a granular event per lifecycle change (vs. polling
# full state snapshots), so the UI can show raw tokens
# (on_chat_model_stream) and per-tool spinners (on_tool_start/on_tool_end).
# Events are serialised to a unified SSE-safe dict so FastAPI/CLI don't
# need to know the LangGraph version.

# The trace id whose Langfuse trace this task has already named (see `_open_trace`).
_llm_trace_named: ContextVar[str | None] = ContextVar("llm_trace_named", default=None)


def _trace_metadata() -> dict[str, str]:
    """The ids that match a Langfuse trace to this turn's log lines (RUNTIME_PATTERNS.md 112). `session_id` is already the thread."""
    bound = {**log_context.current(), **spans.current_ids()}
    return {name: bound[name] for name in ("request_id", "domain", "tenant", "trace_id") if name in bound}


def _trace_fields(name: str, session_id: str, input_text: str) -> dict[str, Any]:
    """What the Langfuse trace is created with. Its id IS the request's trace id, so one id opens the timings and the model's record
    (RUNTIME_PATTERNS.md 113). Langfuse upserts on id: a second graph run in the same request (an unattended turn declining an approval)
    adds its steps to the same trace and must not rename it or replace the person's text with `resume(...)`."""
    fields: dict[str, Any] = {"session_id": session_id, "metadata": _trace_metadata()}
    trace_id = spans.current_ids().get("trace_id")
    if trace_id is None or _llm_trace_named.get() != trace_id:
        fields.update(name=name, input=input_text)
    if trace_id is not None:
        fields["id"] = trace_id
        _llm_trace_named.set(trace_id)
    return fields


def _open_trace(name: str, session_id: str, input_text: str) -> tuple[Any, list[Any]]:
    """Best-effort: open a Langfuse trace and a CallbackHandler scoped to it.

    Returns (trace_or_None, callbacks_list). Never raises — Langfuse is
    optional (see the CallbackHandler import at the top of this module).
    Shared by astream_events_turn and astream_events_resume so both open
    traces the same way (each gets its OWN trace rather than reusing one
    across a pause — see astream_events_resume's docstring for why).
    """
    callbacks = [metrics.MetricsCallbackHandler(), spans.SpanCallbackHandler()]
    trace = None
    if CallbackHandler is not None:
        try:
            # The process-wide client (app/core/llm_tracing.py), not a new one per
            # turn: each construction starts three threads nothing stops.
            lf = llm_tracing.get_langfuse()
            if lf is not None:
                trace = lf.trace(**_trace_fields(name, session_id, input_text))
                # stateful_client (not trace_id) is CallbackHandler's actual
                # parameter for this in langfuse==2.60.10 — passing trace_id
                # raises TypeError, which used to be silently swallowed here,
                # leaving every graph node span unreported.
                callbacks.append(
                    CallbackHandler(stateful_client=trace, session_id=session_id)
                )
        except Exception:  # noqa: BLE001, S110 - Langfuse optional
            pass
    return trace, callbacks


class _TurnTrace:
    """One turn's Langfuse trace, or nothing when Langfuse is off or unreachable.

    A null object: `update` is a no-op without a trace, so `_run_graph_stream` has no `if trace:`
    guard at each of its exits. It also remembers whether an output was ever recorded
    (`finished`), which is what `_turn_trace` uses to finish a trace that no code path did.
    Writes pass straight through to the Langfuse client (whose own `update` is a queued,
    non-blocking call that logs rather than raises), so what reaches it is unchanged.
    """

    def __init__(self, trace: Any = None) -> None:
        self._trace = trace
        self.finished = False

    def update(self, **fields: Any) -> None:
        if "output" in fields:
            self.finished = True
        if self._trace is not None:
            self._trace.update(**fields)

    @property
    def trace_id(self) -> str | None:
        return getattr(self._trace, "id", None)

    def score(self, name: str, value: str, key: str) -> None:
        """A categorical score on this trace. Its id is made from the trace's own, so sending the same name and key again REPLACES it. Like `update` it is
        queued and does not raise (the installed SDK catches everything inside `score`)."""
        if self._trace is not None:
            self._trace.score(id="-".join(part for part in (self._trace.id, name, key) if part), name=name, value=value, data_type="CATEGORICAL")


@contextmanager
def _turn_trace(name: str, session_id: str, input_text: str) -> Iterator[tuple[_TurnTrace, list[Any]]]:
    """Opens a turn's trace (`_open_trace`) and guarantees it leaves with an output. `_run_graph_stream` finishes
    the trace on every exit it can see; this is the net under it, for a failure between opening the trace and
    starting the stream (building the input, say) or any exit it didn't handle, which would leave a trace with
    an input and nothing else, indistinguishable in Langfuse from a turn in flight. Where the stream already
    recorded an output (the usual case) it does nothing.

    A plain `contextmanager`, not an async one, on purpose: nothing awaits on the way out (the update is a
    queued call; this module doesn't flush per turn, since a flush blocks until the queue drains and would
    stall the event loop), and cleanup that awaits while an async generator is closed or cancelled is the
    fragile part. It wraps `_open_trace` rather than replacing it, since that is the seam tests patch.
    """
    raw_trace, callbacks = _open_trace(name, session_id, input_text)
    trace = _TurnTrace(raw_trace)
    try:
        yield trace, callbacks
    except BaseException as exc:
        if not trace.finished:
            if isinstance(exc, GeneratorExit):
                trace.update(output="[abandoned: stream closed before the turn finished]", level="WARNING")
            elif isinstance(exc, asyncio.CancelledError):
                trace.update(output="[cancelled: task cancelled]", level="WARNING")
            else:
                trace.update(output=f"error: {exc}", level="ERROR")
        raise


def _checkpoint_refusal_code(error: str) -> ErrorCode:
    """The code for what `resumability_error_async` refused with: its text starts with the reason (`checkpoint_lost: ...`,
    `checkpoint_incompatible: ...`), which `hitl.py` also counts as `agent_checkpoint_issue_total{reason}`."""
    return ErrorCode.CHECKPOINT_INCOMPATIBLE if error.startswith("checkpoint_incompatible") else ErrorCode.CHECKPOINT_LOST


async def _run_graph_stream(graph: AgentGraph, graph_input: dict[str, Any] | Command[Any] | None, cfg: RunnableConfig, trace: _TurnTrace, cancel_check: CancelCheck | None = None) -> AsyncGenerator[dict[str, Any], None]:
    """Shared core of astream_events_turn/astream_events_resume: drives one `graph.astream_events()` call,
    translates events into typed shapes, and yields exactly one terminal event.

    - `{"type": "approval_required", "tool_calls": [...], "approval_id": ..., "items": [...]}`: paused at human_approval's interrupt
      (graph/hitl.py); resume via `astream_events_resume`.
    - `{"type": "tool_start"}` / `{"type": "tool_end"}`: announced by the tools node (graph/tool_node.py), a subagent's calls included, tagged with its name and the delegating call.
    - `{"type": "retry"}` (NOT terminal): discard everything streamed so far, because it was rejected or
      replaced (else old and retried answers render concatenated). A NODE announces it (`graph/stream_events.py`,
      `adispatch_custom_event`), and this function forwards the announcement without knowing which node it was:
      - `retry_output`: check_output rejected the answer; the loop to `agent` supplies fresh tokens;
      - `check_output` itself, when it inserted a missing citation marker after the answer streamed: no
        `agent` call follows, so the announcement carries the corrected text too and it is forwarded as a
        "token" after the "retry";
      - `retry_exhausted`: `graph_edge_route_after_check_output` gave up after MAX_CONSECUTIVE_SAME_RETRY_REASON and replaces
        the message the same way, EXCEPT for checks marked `trust_on_exhaust` (a real answer merely missing
        its marker), where it announces nothing, since a "retry" would blank a good answer with nothing to follow.
      A nested `run_subagent` graph shares those node names, so every announcement tagged
      `metadata.subagent_name` is ignored.
      A fourth source is a model stream that broke part-way and that the `agent` node's retry policy ran
      again (pattern 7): the second attempt's tokens would follow the first's, so a model call that starts
      while the previous one is still open, and had sent tokens, announces the restart the same way.
      A node can also ask for tokens to be held back before they stream (`hold`, never forwarded; `held_answer.py`), so an answer that is about to
      be taken back is never shown (pattern 105).
    - `{"type": "compacted"}` (NOT terminal): `compact_history` (pattern 41) trimmed context before `agent`
      ran, and said so the same way. Informational; fires only when it trimmed something.
    - what the output checks found is announced the same way but never forwarded: it scores the trace (`check_scores.py`, RUNTIME_PATTERNS.md 127).
    - `{"type": "citations", "items": [...]}` / `{"type": "followups", "items": [...]}`: just before "done",
      when the answer cited something / suggest_followups (pattern 27) produced any.
    - `{"type": "usage", ...}`: after those, what the turn's model calls used (runtime/usage.py).
    - `{"type": "done"}`: the turn finished. With `message_id` when it ended in an answer, which is what a rating names it by.
    - `{"type": "error", "content": "<message>"}`: also a user-initiated stop (TurnCancelledError), a terminal
      envelope like any error (pattern 30).

    Handles Langfuse trace update/flush and turn metrics for both entry points. `cancel_check` (optional)
    forwards to `_iterate_with_timeout`; only agent_worker.py's turn-job dispatch passes one today.
    """
    trace = trace if isinstance(trace, _TurnTrace) else _TurnTrace(trace)
    start = time.monotonic()
    final_answer: list[str] = []
    used_citations: list[dict[str, Any]] = []
    ungrounded_claims_count = 0
    followups: list[str] = []
    usage: dict[str, Any] | None = None
    synthetic_token = ""
    # A failed model call emits on_chat_model_start and some on_chat_model_stream but never on_chat_model_end,
    # a finished one always does: so a start while a call is still open, one that had sent tokens, is a retry.
    model_call_open = False
    open_call_streamed = False
    first_token_seen = False  # what a person waits before they see anything: agent_first_token_seconds (R17)
    held = HeldAnswer()
    checks = CheckScores(trace.score)

    def answer_token(text: str) -> dict[str, Any]:
        """The "token" event for text a person is about to see, whether it streamed straight through or was held first."""
        nonlocal first_token_seen
        if not first_token_seen:
            first_token_seen = True
            metrics.agent_first_token_seconds.observe(time.monotonic() - start)
        final_answer.append(text)
        return {"type": "token", "content": text}

    try:
        async for event in _iterate_with_timeout(
            graph.astream_events(graph_input, config=cfg, version="v2"),
            REQUEST_TIMEOUT_SECONDS,
            cancel_check=cancel_check,
        ):
            kind = event["event"]
            event_metadata = event.get("metadata", {})
            is_answer_call = event_metadata.get("langgraph_node") == "agent" and not event_metadata.get("subagent_name")

            if kind == "on_chat_model_start" and is_answer_call:
                if model_call_open and open_call_streamed:
                    final_answer.clear()
                    metrics.agent_stream_restarted_total.inc()
                    yield {"type": "retry"}
                model_call_open, open_call_streamed = True, False

            elif kind == "on_chat_model_end" and is_answer_call:
                model_call_open = False
                if released := held.call_ended(called_a_tool=bool(getattr(event["data"].get("output"), "tool_calls", None))):
                    yield answer_token(released)

            elif kind == "on_chat_model_stream" and is_answer_call:
                # astream_events emits on_chat_model_stream for EVERY
                # chat-model call in the graph, not just the main answer —
                # without this filter, suggest_followups (pattern 27) and
                # compact_history (pattern 41)'s own separate llm.invoke()
                # calls streamed as "token" events too, concatenating onto
                # the real answer with no separator (a real bug). `metadata.
                # langgraph_node == "agent"` isolates the main-answer node.
                #
                # `not subagent_name` guards a second source of the same
                # problem: app/agent/tools/run_subagent.py::run_subagent_impl threads this turn's
                # callbacks into a NESTED graph invoke() (built via
                # build_subagent_graph(), so it also has a node named "agent") for
                # correct child-span tracing — without this guard its
                # internal reasoning tokens would leak into the main answer
                # stream, indistinguishable from it. `parent_ids` can't
                # discriminate here (even top-level events nest 2+ levels
                # deep); `metadata.subagent_name`, stamped only on the
                # nested run's own config, can.
                content = text_content(event["data"]["chunk"].content)
                if content and (released := held.feed(content)):
                    open_call_streamed = True
                    yield answer_token(released)

            elif kind == "on_custom_event" and event["name"] == STREAM_EVENT:
                # A node announced what the client should see (`graph/stream_events.py`): the runtime no longer recognises nodes by name. A nested
                # `run_subagent` graph shares the node names and its announcements arrive on THIS stream, tagged `metadata.subagent_name`. Its tool
                # calls are shown, tagged with whose they are. Everything else describes the subagent's own turn: acting on it cleared the parent's
                # answer and showed the subagent's text as the answer.
                announced = event["data"]
                subagent_name = event_metadata.get("subagent_name")
                if announced["type"] in ("tool_start", "tool_end"):
                    # `parent_call_id`: the name alone cannot say whose a step is when one specialist is asked twice at once.
                    whose = {"subagent": subagent_name, "parent_call_id": event_metadata.get("parent_call_id")} if subagent_name else {}
                    yield {**announced, **whose}
                elif subagent_name:
                    continue
                elif announced["type"] == "verdict":
                    checks.judged(announced["fired"], announced["answer"])  # scores the trace; not for the client
                elif announced["type"] == "hold":
                    held.hold(announced["until"])  # from `agent`, before its call; not for the client
                elif announced["type"] == "release":
                    if released := held.release():
                        yield answer_token(released)
                elif announced["type"] == "retry":
                    # Nothing to discard on screen when all there was to discard was held: a `retry` would show "revising" about text nobody saw.
                    unseen = held.pending and not final_answer
                    held.discard()
                    final_answer.clear()
                    if not unseen:
                        yield {"type": "retry"}
                elif announced["type"] == "token":
                    # The replacement text after a `retry`: no model call follows to stream a new one, and the trace and the fallback read `final_answer`.
                    yield answer_token(announced["content"])
                elif announced["type"] == "compacted":
                    yield {"type": "compacted"}

        # Still held when the run is over: no node said what became of it, and a budget exit replaces an answer without saying so. What is held is only a
        # preview, so send what the checkpoint has. Inside the `try`, so a consumer that stops at this yield is still recorded.
        if held.pending:
            held.discard()
            last = ((await graph.aget_state(cfg)).values.get("messages") or [None])[-1]
            if isinstance(last, AIMessage) and not last.tool_calls and (final_text := text_content(last.content)):
                yield answer_token(final_text)

    except TurnCancelledError:
        # Checked before the generic except below — a deliberate stop gets
        # its own ErrorCode rather than ErrorCode.INTERNAL.
        trace.update(
            output="".join(final_answer) + " [cancelled by user]", level="WARNING"
        )
        await _record_unfinished_turn(graph, cfg, start, "cancelled")
        # After the accounting, which reads the thread as it was. Only a stop the person asked for: a
        # timeout, an error or a closed connection leaves the question in place, so "try again" works.
        await cancelled_turn.discard_cancelled_turn(graph, cfg)
        metrics.agent_streaming_cancellation_total.inc()
        envelope = ErrorEnvelope(code=ErrorCode.CANCELLED, message="Cancelled by user.")
        terminal_event = {"type": "error", "content": envelope.message, **envelope.to_dict()}
    except asyncio.CancelledError:
        # Real asyncio task cancellation (ASGI teardown on disconnect, an
        # outer wait_for timing out, etc.) — distinct from TurnCancelledError's
        # cooperative Redis-flag poll. CancelledError is a BaseException
        # (Python 3.8+) specifically so `except Exception` below can't
        # swallow it; without this branch a real cancellation skipped both
        # except clauses and the generator died with no clean terminal
        # event or metrics (only Langfuse's own CallbackHandler recorded
        # anything, leaving spans open with raw asyncio internals as the
        # status message). Re-raises after cleanup so the caller (e.g.
        # agent_worker.py's dispatch loop) still sees it.
        trace.update(
            output="".join(final_answer) + " [cancelled: task cancelled]",
            level="WARNING",
        )
        await _record_unfinished_turn(graph, cfg, start, "cancelled")
        metrics.agent_streaming_cancellation_total.inc()
        raise
    except GeneratorExit:
        # The consumer stopped iterating before a terminal event: `aclose()` throws this at
        # whichever `yield` the generator is suspended on. That is what a cancelled or failed
        # consumer leaves behind (the worker's `publish_result` raising mid-loop, a task
        # cancelled while it is awaiting the publish): the cancellation lands in the CONSUMER's
        # frame, not here, so the branch above never sees it. The trace is finished with what
        # had streamed, and the turn is counted under its own outcome, "abandoned", not
        # "cancelled": nobody asked for a stop (`agent_streaming_cancellation_total` is the
        # POST /chat/cancel counter and stays out of it). No terminal event is possible, since a
        # generator being closed must not yield; awaiting is allowed, and
        # `_record_unfinished_turn` is bounded by its own timeout and never raises.
        trace.update(
            output="".join(final_answer) + " [abandoned: stream closed before the turn finished]",
            level="WARNING",
        )
        await _record_unfinished_turn(graph, cfg, start, "abandoned")
        raise
    except Exception as exc:  # noqa: BLE001
        outcome = "timeout" if isinstance(exc, TimeoutError) else "error"
        # asyncio.wait_for's own internal timeout raises a bare TimeoutError with an empty str(exc), so the message is spelled out
        # rather than taken from the exception: the trace of a turn that ran out of time said only "error: ".
        timeout_message = f"Request exceeded {REQUEST_TIMEOUT_SECONDS}s timeout"
        trace.update(output=f"error: {timeout_message if outcome == 'timeout' else exc}", level="ERROR")
        await _record_unfinished_turn(graph, cfg, start, outcome)
        # The caller never sees `str(exc)`: an unexpected exception's text
        # can name an internal host, a SQL fragment or a DSN, and this event
        # crosses the trust boundary (Principle V, pattern 30). The full
        # text is on the trace above; the log line below carries the class
        # only, matching the rest of the repo.
        logger.warning(
            "graph_stream_failed", extra={"error_class": type(exc).__name__, "origin": error_origin(exc)}
        )
        if outcome == "timeout":
            envelope = ErrorEnvelope(code=ErrorCode.TIMEOUT, message=timeout_message)
        elif gateway.note_budget_stop(exc):
            # The gateway's backstop fired: the app-level ceilings did not stop this spend first.
            # Counted and alerted (GatewayBudgetExceeded), and not reported as an anonymous
            # internal error, because it is the one failure whose cause an operator must act on.
            envelope = gateway.budget_envelope()
        else:
            envelope = internal_error_envelope(exc)
        # "content" kept alongside the envelope fields for backward
        # compatibility with existing consumers (chat.py, the web UI) that
        # already read event["content"] — see errors.py's docstring.
        terminal_event = {"type": "error", "content": envelope.message, **envelope.to_dict()}
    else:
        # astream_events() just stops yielding when the run pauses at an
        # interrupt() — no exception, no distinct "paused" event — so
        # check state.next to tell "paused" from "finished". aget_state,
        # not get_state: this runs directly on the checkpointer's own
        # event loop (via init_graph_async()), where only the async
        # accessor is safe (see resumability_error_async's docstring).
        state = await graph.aget_state(cfg)
        interrupts = [intr for task in state.tasks for intr in task.interrupts] if state.next else []
        if interrupts:
            pending = interrupts[0].value
            trace.update(
                output="".join(final_answer) + " [paused: awaiting approval]"
            )
            terminal_event = {
                "type": "approval_required",
                "tool_calls": pending["tool_calls"],
                # Absent from a pause an older build checkpointed.
                **{key: pending[key] for key in PAUSE_FACTS if key in pending},
            }
        elif state.next:
            # Nodes are still pending, but none is waiting at an interrupt: the stream ended while
            # something else was still running on this thread (another message sent into the same
            # conversation at the same moment: the worker's per-thread lock stops that, but the
            # Telegram and CLI paths do not take it). This used to index into an interrupt that was
            # not there, outside every handler above, and escape as a raw IndexError.
            trace.update(output="[ended with work still pending on this thread]", level="ERROR")
            await _record_turn_metrics(time.monotonic() - start, "error", state.values)
            envelope = ErrorEnvelope(
                code=ErrorCode.THREAD_BUSY,
                message="Another turn is already in progress on this conversation. Please wait for it to finish.",
            )
            terminal_event = {"type": "error", "content": envelope.message, **envelope.to_dict()}
        elif not final_answer and not isinstance(((state.values or {}).get("messages") or [None])[-1], AIMessage):
            # The run ended with nothing streamed and no answer message: there is nothing to show,
            # and the last message is not one to show (the fallback below would stream the PERSON'S
            # OWN question back as the answer). That is a run with nothing left to run, e.g. a
            # continuation of a checkpoint whose pending node this build no longer recognises
            # (tests/agent/graph/test_checkpoint_across_a_topology_change.py).
            trace.update(output="[no answer: the run ended with nothing left to run]", level="ERROR")
            await _record_turn_metrics(time.monotonic() - start, "error", state.values)
            envelope = ErrorEnvelope(
                code=ErrorCode.CHECKPOINT_INCOMPATIBLE,
                message="This conversation's saved progress can no longer be continued. Please send your message again.",
            )
            terminal_event = {"type": "error", "content": envelope.message, **envelope.to_dict()}
        else:
            used_citations = state.values.get("used_citations") or []
            ungrounded_claims_count = state.values.get("ungrounded_claims_count") or 0
            followups = state.values.get("followups") or []
            if not final_answer:
                # Nodes that produce a final AIMessage without calling the
                # chat model (reject_input/reject_context/
                # reject_moderation, context_window_exceeded, a
                # semantic-cache hit (pattern 22), or the no_answer safety
                # net) never fire on_chat_model_stream, so final_answer
                # would otherwise be empty and the caller gets only a bare
                # "done" with no answer text (a real bug). Sent as a
                # synthetic "token" event so existing clients render it
                # unchanged.
                final_message = state.values["messages"][-1]
                skipped_text = (
                    final_message.content if isinstance(final_message.content, str) else ""
                )
                if skipped_text:
                    # Append to final_answer too, not just yield — trace.update
                    # below reads final_answer, so skipping this left the
                    # Langfuse trace blank despite the client getting the
                    # real text (a second real bug).
                    final_answer.append(skipped_text)
                    synthetic_token = skipped_text
            trace.update(output="".join(final_answer))
            await _record_turn_metrics(time.monotonic() - start, _turn_outcome(state.values), state.values)
            if "turn_usage" in state.values:  # a graph that records no usage has none to report, which is not the same as none used
                usage = await usage_event(state.values["turn_usage"])
            # Yielded only now, after the turn is recorded: this clause is not covered by the
            # `except` branches above, so a consumer that closed the stream at this yield used
            # to leave a finished turn with a blank trace and no metrics. The client still gets
            # the same events in the same order.
            if synthetic_token:
                if not first_token_seen:  # a cache hit or a rejection: the person's first sight of text, and the fastest turns there are
                    first_token_seen = True
                    metrics.agent_first_token_seconds.observe(time.monotonic() - start)
                yield {"type": "token", "content": synthetic_token}
            rateable = answer_id((state.values.get("messages") or [None])[-1])
            terminal_event = {"type": "done", **({"message_id": rateable} if rateable else {})}
    # No per-turn flush: the shared client's own background consumer sends
    # events as they arrive and app/core/llm_tracing.py flushes it at process exit.
    # The flush that used to live in a `finally` here built a NEW client, whose
    # queue was empty, so it neither flushed this trace nor was free — and a
    # real flush blocks until the queue drains, which would stall the event loop.

    if used_citations or ungrounded_claims_count:
        yield {
            "type": "citations",
            "items": used_citations,
            "ungrounded_claims_count": ungrounded_claims_count,
        }
    if followups:
        # suggest_followups (pattern 27) computes these into
        # state["followups"], but this streaming path never surfaced them
        # until now — the web UI already had follow-up chips with no
        # event feeding them.
        yield {"type": "followups", "items": followups}
    if usage is not None:
        yield usage
    yield terminal_event


async def astream_events_turn(
    text: str,
    thread_id: str,
    ctx: SecurityCtx,
    *,
    require_approval: bool = False,
    read_only: bool = False,
    autonomous: bool = False,
    images: list[str] | None = None,
    cancel_check: CancelCheck | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Production async generator — yields typed event dicts (see
    _run_graph_stream for the full shape list).

    `ctx` is required (see stream_turn's docstring). `require_approval`
    mirrors app/agent/graph/core.py's opt-in HITL gate (graph_edge_route_after_agent): a tool call
    pauses instead of executing, and the caller resumes via
    astream_events_resume(thread_id, approved=..., ctx=...) — see
    app/adapters/inbound/channels/cli/chat.py's `--hitl` mode, which does it through the queue
    (a `resume` job) rather than by calling this module. `images` (pattern 44) is
    optional. `autonomous` (pattern 134) lets the writes the domain and the operator both list run without a pause, for this turn only; ignored with
    `require_approval` or `read_only` and for a platform's user, and an unattended caller has no way to pass it. `cancel_check` forwards to `_run_graph_stream`; only
    agent_worker.py's turn-job dispatch passes one (wired to a Redis flag
    via `POST /chat/cancel`).

    Refused up front (an `error` event, never reaching the graph) if this
    tenant's rolling 24h spend already reached
    MAX_COST_USD_PER_TENANT_PER_DAY, or if UNPRICED_MODEL_POLICY is "block" and
    the chat model has no known price (nothing could be metered).
    """
    if await runtime_module.chat_model_refused_as_unpriced():
        metrics.agent_requests_total.labels(outcome="rejected").inc()
        envelope = runtime_module.model_unpriced_envelope()
        yield {"type": "error", "content": envelope.message, **envelope.to_dict()}
        return
    refusal = await runtime_module.allowance_refusal(ctx)
    if refusal is not None:
        metrics.agent_requests_total.labels(outcome="rejected").inc()
        yield {"type": "error", "content": refusal.message, **refusal.to_dict()}
        return
    # The hold (`_BudgetHold`) is released on every exit of this generator.
    async with _BudgetHold(ctx):
        graph = await runtime_module.init_graph_async()
        pending = await paused_approval_async(graph, {"configurable": {"thread_id": thread_id}})
        if pending is not None:
            # A new turn arriving while this thread is still paused at
            # human_approval — "double texting" onto an approval gate
            # (LangGraph Platform's own term for a new message mid-run; the
            # open-source library leaves handling it to the app, see
            # docs.langchain.com/langsmith/double-texting).
            if pending["resumable"]:
                # Refuse rather than silently cancel: a pending tool_call here
                # is, by construction, non-read_only (TOOL_CAPABILITIES) — an
                # AUTO-cancel on the caller's behalf could discard a mutating
                # action a caller who didn't know it was pending (a second
                # tab, Telegram, a bare API call, a race before the web UI's
                # own session-switcher reshow resolves) never chose to drop.
                # The web UI's own composer already disables itself while
                # paused (`!activeTurn` guard) and re-shows this exact pause
                # on return (GET .../pending_approval), so a caller that goes
                # through it never reaches this branch at all; this is the
                # explicit refusal for everything else.
                envelope = ErrorEnvelope(
                    code=ErrorCode.PENDING_APPROVAL,
                    message="This conversation has a pending approval — approve, reject, or cancel it before sending a new message.",
                    details={"tool_calls": pending["tool_calls"]},
                )
                yield {"type": "error", "content": envelope.message, **envelope.to_dict()}
                return
            # checkpoint_incompatible (schema/topology changed since this
            # thread paused) — refusing here would strand the thread
            # permanently: cancel_run refuses for the identical reason
            # (Command(resume=...) needs to locate the interrupted task in
            # the CURRENT graph object, same as resuming would), so there is
            # no action any caller could take to unblock it. Proceeding is
            # the only path that makes progress; surfaced rather than silent.
            yield {
                "type": "system_note",
                "content": "A previous pending approval on this conversation could not be resumed after an app update; starting a new request.",
            }
        await runtime_module.upsert_session(ctx, thread_id, text)
        def build_input() -> dict[str, Any]:  # called inside the trace: a failure here (a bad image) must still finish it as an error
            # All three are written by every new turn, so none carries into the next. Autonomy is tied to this one question's id (pattern 134).
            author = runtime_module.author_of_message(ctx)  # set only in a shared domain: the message says who wrote it, for the teammates who read it (specs/031)
            question = HumanMessage(content=_build_human_content(text, images), id=str(uuid.uuid4()), additional_kwargs={"author": author} if author else {})
            asked = autonomous and may_ask_for_autonomy(ctx, require_approval=require_approval, read_only=read_only)
            return {"messages": [question], "require_approval": require_approval, "read_only": read_only, "autonomous_message_id": question.id if asked else None}

        async with aclosing(_run_turn("chat-turn-stream", graph, thread_id, ctx, build_input, text, cancel_check, continuing=False)) as events:
            async for event in events:
                yield event


def _release_turn_budget_in_background(ctx: SecurityCtx | None, budget_hold: str | None) -> None:
    """Release a turn's budget hold without awaiting it.

    Fire-and-forget on purpose: the generator's caller (agent_worker.py::_process_turn) releases its
    per-thread lock (streams.py::acquire_thread_lock) only once THAT generator is exhausted, so awaiting a
    Postgres round trip in its `finally` would sit between "terminal event published" and "thread lock
    released". A caller reacting to that event at once (POST /chat/resume the instant a client sees
    approval_required) can land in that window and be spuriously rejected as THREAD_BUSY. Reproduced:
    tests/integration/test_worker_scaling.py's real-subprocess HITL test failed intermittently once this await
    was added.

    Safe to detach: release_turn_budget already fails open (never raises in practice), and a hold that takes a
    few extra milliseconds to clear is harmless; only in_flight_reservation reads it, and it ignores a hold
    older than RESERVATION_STALE_AFTER_MINUTES. Shared by every entry point that reserves (new turn, resume,
    crash-continue) so they can't drift.
    """
    release_task = asyncio.create_task(runtime_module.release_turn_budget(ctx, budget_hold))
    release_task.add_done_callback(_log_if_release_task_failed)


class _BudgetHold:
    """`async with _BudgetHold(ctx):` reserves this turn's worst-case cost against the tenant's in-flight total for the rest of the block and releases it
    on EVERY exit (`_release_turn_budget_in_background`). One place for what the three entry points each did by hand: without the hold a sibling turn for the
    same tenant starting moments later would read nearly the same `spent` this one's own check just read, since the usage events land as each call returns
    but not the calls this turn has yet to make (`runtime/core.py::reserve_turn_budget`). A plain class and not `contextlib.asynccontextmanager`, so a close
    mid-turn (`GeneratorExit`) is handled by nothing but `__aexit__`."""

    def __init__(self, ctx: SecurityCtx) -> None:
        self._ctx = ctx
        self._hold: str | None = None

    async def __aenter__(self) -> "_BudgetHold":
        self._hold = await runtime_module.reserve_turn_budget(self._ctx)
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        _release_turn_budget_in_background(self._ctx, self._hold)
        return False


async def _run_turn(
    name: str,
    graph: AgentGraph,
    thread_id: str,
    ctx: SecurityCtx,
    build_input: Callable[[], dict[str, Any] | Command[Any] | None],
    trace_input: str,
    cancel_check: CancelCheck | None,
    *,
    continuing: bool,
) -> AsyncGenerator[dict[str, Any], None]:
    """What every entry point does once its own checks have passed: open the turn's trace, build the run's config and stream the graph.

    `continuing`: a resume or a crash's continuation, part of a turn an earlier run began; its trail adds to that run's (`trails.py`).

    `build_input` is called INSIDE the trace, as the entry points always did: a failure while building a turn's input (an image that cannot be assembled)
    must still finish the trace as an error and not leave it open with an input and nothing else.

    `astream_events_turn`, `astream_events_resume` and `astream_events_continue_turn` each built the same config and held the same `aclosing`; this is that, once.
    `aclosing` on EVERY inner generator is not optional, and it is two layers now: here around `_run_graph_stream`, and in each entry point around this generator.
    A bare `async for` does not close what it iterates when the OUTER generator is closed, so its own cleanup (the trace, the abandoned-turn metrics) would run
    late, from the event loop's finalizer hook (`.claude/rules/runtime-reliability.md`). `name` is the trace's, and
    `trace_input` is what it is opened with (the person's text, `resume(...)`, `continue(...)`; PRODUCTION_REVIEW.md R35, part B)."""
    # Marked before the graph can pause, and settled by how the run ends: `GET /chat/approvals` reads marked conversations only, so a mark may say "may be
    # waiting" when nothing is, never the reverse. A run that dies without an end leaves it set (RUNTIME_PATTERNS.md 123). The same write clears what an earlier
    # turn's stop left (163): this one is running.
    await runtime_module.mark_turn_end(ctx, thread_id, waiting=True, stopped=None)
    with _turn_trace(name, thread_id, trace_input) as (trace, callbacks):
        cfg: RunnableConfig = {
            "configurable": {"thread_id": thread_id, "ctx": ctx},
            "callbacks": callbacks,
            "recursion_limit": runtime_module.RECURSION_LIMIT,
        }
        # Run metadata is copied onto every span and generation of the turn (Langfuse's callback handler), so answers can be compared by what
        # the model was told. A hand-built graph in a test has no version.
        if version := getattr(graph, "prompt_version", None):
            cfg["metadata"] = {"prompt_version": version}
        if trace.trace_id:
            cfg["configurable"][ANSWER_TRACE_KEY] = trace.trace_id  # noted on the answers this run writes (graph/utils.py::keeping_the_trace)
        trail = TurnTrail()
        async with aclosing(_run_graph_stream(graph, build_input(), cfg, trace, cancel_check=cancel_check)) as events:
            async for event in events:
                trail.see(event)
                if event["type"] in ("approval_required", "done", "error"):
                    # Before the yield: a consumer may stop at the last event, and a client re-reads the transcript as soon as it sees it.
                    waiting = await _settle_turn_end(graph, cfg, ctx, thread_id, event)
                    await keep_trail(ctx, thread_id, event, trail, continuing=continuing, waiting=waiting)
                    await note_turn(graph, cfg, ctx, thread_id, runtime_module.current_domain(), event)
                yield event


def stop_reason(event: dict[str, Any]) -> str:
    """What the conversation's row says about a turn that ended on an error event: the person-facing kind, never the exception's text."""
    code = event.get("code")
    return code if code in (ErrorCode.TIMEOUT.value, ErrorCode.CANCELLED.value) else "error"


async def _settle_turn_end(graph: AgentGraph, cfg: RunnableConfig, ctx: SecurityCtx, thread_id: str, event: dict[str, Any]) -> bool | None:
    """Records what a run's last event says: whether it is paused, and why it stopped when it did not finish (RUNTIME_PATTERNS.md 123 and 163). An error says
    nothing either way about a pause (a timeout, a stop, a model failure), so the checkpoint is asked; if it cannot be read, the mark stays set and nothing
    is recorded. A turn that paused or answered clears what an earlier one left. Returns whether the conversation is paused now, None when unknown."""
    stopped: str | None = None
    if event["type"] == "error":
        try:
            waiting = await asyncio.wait_for(paused_approval_async(graph, cfg), timeout=2.0) is not None
        except Exception as exc:  # noqa: BLE001 - a set mark costs one checkpoint read later; the turn's own error must still reach the person
            logger.warning("approval_mark_not_settled", extra={"error_class": type(exc).__name__})
            return None
        stopped = None if waiting else stop_reason(event)  # a pause is waiting, not stopped
    else:
        waiting = event["type"] == "approval_required"
    await runtime_module.mark_turn_end(ctx, thread_id, waiting=waiting, stopped=stopped)
    return waiting


def _log_if_release_task_failed(task: asyncio.Task[Any]) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning(
            "tenant_budget_release_task_failed", extra={"error_class": type(exc).__name__}
        )


async def astream_events_turn_unattended(
    text: str,
    thread_id: str,
    ctx: SecurityCtx,
    *,
    require_approval: bool = False,
    read_only: bool = False,
    images: list[str] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """astream_events_turn, but auto-declines an approval_required pause instead of yielding it, for callers with
    no human on this end: telegram.py (no inline-keyboard approve/reject UX) and fire-and-forget callers
    (pattern 43). Never approves.

    The decline is a LOOP bounded by `UNATTENDED_MAX_DECLINE_ROUNDS`, not one round. Real bug (fixed): after
    the first decline the model can re-request the same gated write, pausing again; a single-round version
    forwarded that second `approval_required` and left the checkpoint paused, so every later message was
    refused with "pending approval" and the first got an empty reply (GRAPH_PATTERNS.md pattern 8). Each
    decline counts `agent_unattended_pause_total`.

    If the model still asks at the ceiling, the run is CANCELLED (`cancel_run`) so the conversation is never
    left paused, and one assistant-visible message says the action needs a person's approval and was not done.
    Exactly one terminal event is yielded either way. Fails closed throughout: a declined or cancelled action
    never runs.
    """
    async with aclosing(
        _decline_every_pause(
            astream_events_turn(text, thread_id, ctx, require_approval=require_approval, read_only=read_only, images=images),
            thread_id,
            ctx,
        )
    ) as events:
        async for event in events:
            yield event


async def astream_events_continue_turn_unattended(thread_id: str, ctx: SecurityCtx) -> AsyncGenerator[dict[str, Any], None]:
    """`astream_events_continue_turn`, with `astream_events_turn_unattended`'s decline loop.

    The reclaim path (`agent_worker.py`) continues a crashed turn through this when the job
    was unattended (a Telegram message). Continuing through the plain function would hand an
    `approval_required` to a channel that cannot answer it and leave the conversation paused
    — the stranded-pause bug the decline loop exists to prevent (pattern 8) — so a retry has
    to be as unattended as the first attempt was.
    """
    async with aclosing(
        _decline_every_pause(astream_events_continue_turn(thread_id, ctx), thread_id, ctx)
    ) as events:
        async for event in events:
            yield event


async def _decline_every_pause(first_run: AsyncGenerator[dict[str, Any], None], thread_id: str, ctx: SecurityCtx) -> AsyncGenerator[dict[str, Any], None]:
    """Forwards `first_run`'s events, then declines each approval pause it ends at.

    The one implementation behind `astream_events_turn_unattended` and
    `astream_events_continue_turn_unattended`, so a new unattended entry point cannot drift
    from the ceiling and the cancel-on-ceiling behaviour documented on the first of them.
    """
    paused = False
    pending_tools: list[str] = []

    async def _drain(stream: AsyncGenerator[dict[str, Any], None]) -> AsyncGenerator[dict[str, Any], None]:
        """Forward every event except a pause, which is held back and recorded
        in `paused`/`pending_tools` (a separate flag: a pause is a pause even
        if its tool list were somehow empty)."""
        nonlocal paused
        paused = False
        pending_tools.clear()
        # `aclosing` here and on the two loops over `_drain` below: this wrapper holds three
        # generators open at once, and a consumer that stops early closes only the outermost
        # (see `aclosing` in `astream_events_turn`), so each must close the one it drives.
        async with aclosing(stream):
            async for event in stream:
                if event.get("type") == "approval_required":
                    paused = True
                    pending_tools.extend(tc.get("name", "?") for tc in event.get("tool_calls", []))
                    continue
                yield event

    async with aclosing(_drain(first_run)) as events:
        async for event in events:
            yield event

    declines = 0
    while paused:
        if declines >= UNATTENDED_MAX_DECLINE_ROUNDS:
            names = ", ".join(sorted(set(pending_tools))) or "an action"
            await cancel_run(thread_id, ctx)
            yield {
                "type": "token",
                "content": (
                    f"That needs a person's approval ({names}), which this channel can't provide — "
                    "so it wasn't done."
                ),
            }
            yield {"type": "done"}
            return
        declines += 1
        metrics.agent_unattended_pause_total.inc()
        # admitted=True: this decline is a step of the request that already passed the
        # allowance at its start. Re-checking here could refuse it and leave the
        # conversation paused — the stranded-pause bug this loop exists to prevent.
        async with aclosing(_drain(astream_events_resume(thread_id, approved=False, ctx=ctx, admitted=True))) as events:
            async for event in events:
                yield event


def answer_refusal(pending: dict[str, Any] | None, ctx: SecurityCtx) -> ErrorEnvelope | None:
    """Why `ctx` may not approve or reject this pause although they may answer the conversation's others, or None (specs/038 US7, ACCESS_PATTERNS.md 205).
    Counted and logged here, for both callers: the API before it queues the answer, and `astream_events_resume`."""
    approvable_by = (pending or {}).get("approvable_by")
    if may_answer(ctx["principal"], approvable_by):
        return None
    metrics.agent_human_approval_total.labels(decision="not_owner").inc()
    logger.warning("approval_refused_not_owner", extra={"approval_id": (pending or {}).get("approval_id")})
    accounts = bounded(", ".join((approvable_by or {}).get("accounts") or ["a personal account"]), 200)
    return ErrorEnvelope(
        code=ErrorCode.APPROVAL_OWNER_ONLY,
        message=f"Only the owner of {accounts} can approve or reject this, because it would act through their account. Nothing was decided.",
    )


async def astream_events_resume(
    thread_id: str, *, approved: bool, ctx: SecurityCtx, approval_id: str | None = None, cancel_check: CancelCheck | None = None, admitted: bool = False
) -> AsyncGenerator[dict[str, Any], None]:
    """Resume a turn paused by astream_events_turn(require_approval=True): the streaming counterpart of
    `graph.invoke(Command(resume=approved), config)`. `thread_id` must match the paused turn.

    `cancel_check` (optional) forwards to `_run_graph_stream`. Without it a `POST /chat/cancel` after approval
    set a flag nothing polled, so the approved write, the model call reading its result and any more tool
    rounds ran to the end. It is polled before the first event: a cancel between approval and the worker
    picking the job up stops the turn *before* the approved tool runs; a later one stops it at the next event
    boundary (a running tool call finishes). Callers with no cancel path (`astream_events_turn_unattended`,
    chat.py) pass nothing.

    `ctx` is required and re-supplied: `config["configurable"]` doesn't persist across a resume (verified), so
    whoever resolves the approval re-asserts identity. (A stricter check, e.g. resuming principal must match
    the pausing tenant, would go here; today `resumability_error_async` checks only checkpoint build
    compatibility.)

    It opens its own Langfuse trace (correlated by session_id) because the approval wait can be arbitrarily
    long, and checks `resumability_error_async` here, the entry most likely to hit a stale checkpoint.

    The allowance is checked like a new turn's (spec 008 A6, FR-022): by approval the tenant may be well past
    its ceiling, and a resume runs a tool and calls the model again. The paused turn's hold was released at
    the pause, so a resume takes its own. A refused resume leaves the thread paused (the caller can still
    cancel: `cancel_run` is never gated) and keeps the pending action.

    `admitted=True` skips the check for a resume that is a step of a request which already passed it
    (`astream_events_turn_unattended`'s decline loop), where refusing would strand the conversation at its
    pause.

    `approval_id` names the pause being answered (`approval_required`'s). One that is not the pause waiting now is refused
    (`approval_superseded`) and nothing runs: a double click, an old tab or a job run again after a crash must not approve what nobody was
    shown (pattern 119). None answers whatever is pending, as before. The check and the resume are not one step; the worker's per-thread
    lock is what keeps another job from changing the pause between them.

    A pause on a call that would act through somebody's personal account is refused to anyone but that person (`answer_refusal`), approving and
    rejecting alike. The API asks the same question first, for a plain 403; this one is authoritative, because only here is the pause that is
    answered the pause that was read.
    """
    refusal = None if admitted else await runtime_module.allowance_refusal(ctx)
    if refusal is not None:
        metrics.agent_requests_total.labels(outcome="rejected").inc()
        yield {"type": "error", "content": refusal.message, **refusal.to_dict()}
        return
    async with _BudgetHold(ctx):
        graph = await runtime_module.init_graph_async()
        error = await resumability_error_async(graph, {"configurable": {"thread_id": thread_id}})
        if error:
            envelope = ErrorEnvelope(code=_checkpoint_refusal_code(error), message=error)
            yield {"type": "error", "content": envelope.message, **envelope.to_dict()}
            yield {"type": "done"}
            return
        pending = await paused_approval_async(graph, {"configurable": {"thread_id": thread_id}})
        if approval_id is not None and (pending is None or pending["approval_id"] != approval_id):
            metrics.agent_human_approval_total.labels(decision="superseded").inc()
            envelope = ErrorEnvelope(code=ErrorCode.APPROVAL_SUPERSEDED, message="This request was replaced by a newer one, so nothing was decided.")
            yield {"type": "error", "content": envelope.message, **envelope.to_dict()}
            return
        not_theirs = answer_refusal(pending, ctx)
        if not_theirs is not None:
            yield {"type": "error", "content": not_theirs.message, **not_theirs.to_dict()}
            return

        async with aclosing(
            _run_turn("chat-turn-stream-resume", graph, thread_id, ctx, lambda: Command(resume=approved), f"resume(approved={approved})", cancel_check, continuing=True)
        ) as events:
            async for event in events:
                yield event


async def astream_events_continue_turn(thread_id: str, ctx: SecurityCtx, cancel_check: CancelCheck | None = None) -> AsyncGenerator[dict[str, Any], None]:
    """Continue a `"turn"` that started (its `HumanMessage` is checkpointed) but crashed before finishing: the
    streaming counterpart of `graph.astream_events(None, config)`. The ONLY caller is `agent_worker.py`'s
    reclaim path, for a job `_classify_reclaimed_turn` proved is genuinely mid-flight: not paused at
    `human_approval` (`astream_events_resume`'s job), not already finished.

    Why it is safe even if the crashed attempt already ran a mutating/outward tool, with no per-tool
    capability check: passing `None` as input (not a fresh `{"messages": [...]}`) makes LangGraph's Pregel
    loop set `is_resuming=True` and proceed from where THIS checkpoint's unfinished superstep left off,
    matching any already-recorded task write instead of re-executing it (read in `langgraph==1.0.1`'s
    `pregel/_loop.py::PregelLoop._match_writes`, fed from `checkpoint_pending_writes`, which
    `AsyncPostgresSaver` persists per task, not only at superstep boundaries). A completed tool call is never
    run twice. This is the mechanism that already makes `astream_events_resume` safe to retry, extended to an
    ordinary crashed turn. Writes are matched by task id, which a LangGraph upgrade can change: work that
    finished but was not yet checkpointed would then run again, which is why a deploy drains the workers
    (pattern 16) and why `idempotent()` keys on `tool_call_id`.

    Contrast with re-issuing `astream_events_turn` (what a naive crash retry does): REAL input hits
    `Loop._first`'s other branch, which discards the previous checkpoint's unfinished-task writes and starts a
    fresh superstep sequence: a new `agent` call with new `tool_call_id`s unrelated to the crashed attempt's.
    `app/core/tool_idempotency.py` dedupes by `tool_call_id`, so it can't catch a duplicate there, which is
    why restarting a turn that already ran a mutating tool used to be dead-lettered. Continuing instead of
    restarting closes that gap structurally, rather than by scanning for which tools are dangerous to repeat.

    No `upsert_session`, deliberately: the thread is already mid-turn.

    The allowance is NOT re-checked here, unlike `astream_events_resume` (spec 008 A6): this retries
    already-admitted work, and refusing could strand a turn that already ran a mutating tool, the state this
    path exists to finish. The overshoot is bounded by that turn's own `MAX_COST_USD_PER_TURN`. It does take a
    hold, since the crashed worker's was lost with it and this turn's remaining spend would otherwise be
    invisible to its siblings' checks.
    """
    async with _BudgetHold(ctx):
        graph = await runtime_module.init_graph_async()
        state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        if state.next and any(task.interrupts for task in state.tasks):
            # The crashed attempt reached a pause and died before it could say so: a turn that paused just after it was judged, or a reclaimed
            # resume whose approved call had led to a second pause. Feeding `None` into an interrupted task supplies no resume value, so the pause
            # is told as the dead worker would have told it, for a person to answer.
            asked = next(intr.value for task in state.tasks for intr in task.interrupts)
            yield {"type": "approval_required", "tool_calls": asked["tool_calls"], **{key: asked[key] for key in PAUSE_FACTS if key in asked}}
            return

        async with aclosing(
            _run_turn("chat-turn-stream-continue", graph, thread_id, ctx, lambda: None, "continue(crash-recovery)", cancel_check, continuing=True)
        ) as events:
            async for event in events:
                yield event


async def cancel_run(thread_id: str, ctx: SecurityCtx) -> bool:
    """Cancel a run paused at human_approval (pattern 36) by resuming with
    `CANCEL_SENTINEL` — a third outcome distinct from True/False:
    `human_approval` treats it as an abort where the gated action never
    runs and the model never gets a turn to react (a caller-initiated
    stop, not feedback for another attempt). Because it spends nothing it is
    deliberately NOT subject to the tenant allowance: an over-budget tenant must
    always be able to clear a paused conversation.

    Returns `True` if a paused run was cancelled, `False` if there was
    nothing to cancel (a stale/missing checkpoint per
    `resumability_error_async` — not an error worth raising).
    """
    graph = await runtime_module.init_graph_async()
    error = await resumability_error_async(graph, {"configurable": {"thread_id": thread_id}})
    if error:
        return False
    cfg: RunnableConfig = {"configurable": {"thread_id": thread_id, "ctx": ctx}, "recursion_limit": runtime_module.RECURSION_LIMIT}
    await graph.ainvoke(Command(resume=CANCEL_SENTINEL), config=cfg)
    await runtime_module.mark_approval_waiting(ctx, thread_id, waiting=False)
    metrics.agent_cancellation_total.inc()
    # No worker job ran, so nothing else tells the pages that may read this conversation that the pause is over (specs/035).
    await hints.announce(ctx, thread_id, "settled")
    return True


async def get_session_messages(thread_id: str, *, limit: int | None = None, before: int | None = None) -> list[dict[str, Any]]:
    """Session-switcher transcript replay (`GET /chat/sessions/{thread_id}/messages`, app/adapters/inbound/api/routers/chat.py).
    It reads the same Postgres checkpointer every resume/cancel path uses (`chat_sessions` in
    app/agent/runtime/sessions.py holds only title and timestamps, not content).

    No `ctx` here on purpose: a thread_id's checkpoint carries no owner. Ownership (does this thread belong to
    the caller's tenant+principal) is the CALLER's job, via `sessions.list_sessions`, before calling this.

    Returns `[{"index": int, "role": "user"|"assistant"|"system", "text": str}, ...]`, an answer also with the `message_id` a rating names it by
    (`transcript.answer_id`): a replay of what the user actually saw (`transcript.visible_messages`), not a forensic trace (that's Langfuse).

    `index` is a message's position in the whole filtered transcript, counted from 0. `before` keeps only the messages with a smaller index and `limit`
    the last that many of those, taken AFTER the filtering above (a page of 50 is 50 things a person saw, not 50 stored messages). With neither, it is the
    whole transcript, as before. A page is read from the full state every time (the checkpointer cannot slice a channel), so this bounds what is sent, not
    what is read, and a `compact_history` run between two requests renumbers the older part (PRODUCTION_REVIEW.md R27).
    """
    graph = await runtime_module.init_graph_async()
    state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    messages: list[dict[str, Any]] = []
    for role, text, message in visible_messages(state.values.get("messages", [])):
        rateable = answer_id(message)
        author = message.additional_kwargs.get("author") if role == "user" else None
        start = parse_first_message(text) if role == "user" and not messages and thread_id.startswith(THREAD_PREFIX) else None
        if start is not None:
            # A system run's opening is the server's instruction to the agent, not something a person said: shown as who started it and for what (specs/034, Part 5).
            parts = {"playbook": start.playbook, "reference": start.ref, "labels": list(start.labels)}
            if trace_id := first_trace_id(state.values.get("messages", [])):
                parts["trace_id"] = trace_id
            messages.append({"index": 0, "role": "system", "text": describe_start(start), "origin": "system_run", "start": parts})
            continue
        messages.append({"index": len(messages), "role": role, "text": text, **({"message_id": rateable} if rateable else {}), **({"author": author} if isinstance(author, str) and author else {})})
    page = messages if before is None else messages[:before]
    return page if limit is None else page[-limit:]


async def get_pending_approval(thread_id: str) -> dict[str, Any] | None:
    """Session-switcher pause check
    (`GET /chat/sessions/{thread_id}/pending_approval`, app/adapters/inbound/api/routers/chat.py) —
    lets the web UI re-show the approve/reject banner when the user
    returns to a thread that's still paused at human_approval, instead of
    looking idle (its own `activeTurn` is in-memory JS state a page
    reload/session switch never repopulates; `get_session_messages` above
    already skips a tool-calling `AIMessage` with no text, so a paused
    turn otherwise renders as if nothing happened after the user's last
    message).

    No `ctx`, same reasoning as `get_session_messages`. Returns `None` if
    not paused, else `{"tool_calls": [...], "resumable": bool}` —
    `resumable=False` means `state_schema_version` no longer matches this
    build (see `resumability_error_async`'s docstring); the caller should
    show that as unresumable rather than a working Approve button.
    """
    graph = await runtime_module.init_graph_async()
    return await paused_approval_async(graph, {"configurable": {"thread_id": thread_id}})
