"""Generic infrastructure helpers with no dependency on any node's own logic:
`instrumented` (structured lifecycle logging wrapper applied at graph-registration time),
`named_edge` (registers a conditional edge's router under the name a checkpoint stores it by, whatever the function is called),
`friendly_tool_error` (ToolNode's error-recovery formatter), `make_llm` (the chat client factory: the
configured alias, endpoint and tool shape, built by the `ChatModels` port) and `without_tools` (the same client with the tool schemas taken off).

`make_llm` takes the model, endpoint and key as arguments, defaulting to the configured ones. A
caller that wants a different endpoint (a test pointing the graph at a local Ollama) passes it:
`GraphDeps(llm_factory=functools.partial(make_llm, model=..., base_url=...))`. There is no module
global to monkeypatch.
"""
import asyncio
import functools
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from typing import Any, TypeAlias, TypeVar, cast

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableBinding
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import BaseTool
from langgraph.errors import GraphBubbleUp

from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.core import spans
from app.core.config import CHAT_MODEL, OPENAI_API_BASE, OPENAI_API_KEY, settings
from app.core.errors import is_store_error
from app.core.tool_idempotency import MutatingToolTimedOutError
from app.core.tool_schema import strict_tool_schema
from app.ports.outbound.llm import ChatModel, chat_models

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])
# A graph node: `(state)` or `(state, config)` returning the state update, sync or async (`instrumented` handles both).
NodeFn: TypeAlias = Callable[..., "dict[str, Any] | Awaitable[dict[str, Any]]"]
# A conditional edge's router: `(state)` returning the node(s) to run next.
RouterFn: TypeAlias = Callable[..., Any]


def _note_the_trace(result: Any) -> Any:
    trace_id = ensure_config().get("configurable", {}).get(ANSWER_TRACE_KEY)
    messages = result.get("messages") if trace_id and isinstance(result, dict) else None
    for message in messages if isinstance(messages, list) else [messages]:
        if isinstance(message, AIMessage):
            message.additional_kwargs.setdefault(ANSWER_TRACE_KEY, trace_id)  # a message a node only copied keeps the trace it was written in
    return result


def keeping_the_trace(fn: F) -> F:
    """Notes on every answer a node adds which Langfuse trace it was written in (`messages.ANSWER_TRACE_KEY`). Applied to every node at registration,
    because more than the model writes answers (a cached one, a refusal, a fallback). Without tracing there is no id and nothing is changed."""
    if asyncio.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            return _note_the_trace(await fn(*args, **kwargs))

        return cast(F, async_wrapper)

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return _note_the_trace(fn(*args, **kwargs))

    return cast(F, wrapper)


def named_edge(router: RouterFn, name: str) -> RouterFn:
    """`router`, registered with LangGraph under `name` whatever the function is called.

    Under LangGraph 0.2 a checkpoint recorded a conditional edge under this name, so renaming the function stranded a turn left mid-flight.
    Since 0.3 it records the target node instead (GRAPH_PATTERNS.md 16, `tests/agent/graph/test_checkpoint_across_a_topology_change.py`);
    `build_graph` still registers every router through here under the name in `EDGE_CHANNEL_NAMES`, which labels the edge in the builder.
    `functools.wraps` carries the return annotation across: LangGraph reads a `Literal[...]` return as the edge's targets.
    """

    @functools.wraps(router)
    def named(state: Any) -> Any:
        return router(state)

    named.__name__ = name
    return named


def _run_id_after(result: Any, before: str) -> str:
    """The node that STARTS a turn (`validate_input`) returns the turn's `run_id`; the state it was given still holds the previous turn's, so
    its own line was filed under the wrong turn."""
    return str(result.get("run_id", before)) if isinstance(result, dict) else before


def _node_span(node_name: str) -> AbstractContextManager[Any]:
    """The node's span (app/core/spans.py): its log lines carry its id, and its model and tool calls are its children. A pause
    (`GraphBubbleUp`) is control flow, not an error."""
    return spans.span(f"node {node_name}", attributes={"agent.node": node_name}, expected=(GraphBubbleUp,))


def instrumented(node_name: str) -> Callable[[F], F]:
    """Wrap a node with structured start/complete/failed/paused lifecycle logs.

    Applied once, at registration (build_graph), to every node, never hand-rolled inside one, so the logged
    field set can't drift and plain node functions stay directly callable from tests.

    Logs carry node name, run_id, outcome and duration_ms, NEVER message content or the state dict, which
    would be a second, unscrubbed, non-expiring copy of prompt/document text outside Langfuse
    (GRAPH_PATTERNS.md pattern 14).

    `human_approval`'s `interrupt()` raises `GraphInterrupt` (a `GraphBubbleUp`) to pause the run: normal
    control flow, logged as `node_paused` and re-raised untouched, not `node_failed`.

    `node_started` is DEBUG and the rest are INFO: a turn runs 25 to 30 nodes and logging both ends of each at INFO was
    that many lines per turn for no more information, since `node_completed` carries the node, the run, the outcome and
    the duration (PRODUCTION_REVIEW.md R35, part C).

    Async-aware: nodes that call an LLM or hit Redis/Qdrant/ml-service (`agent`, `compact_history`,
    `suggest_followups`, `check_semantic_cache`, `retrieve_context`, `write_semantic_cache`, `moderate_input`)
    are `async def`, so their I/O waits on the event loop instead of occupying LangChain's shared default
    executor (`min(32, cpu_count+4)` threads): raising this app's concurrency to 50 barely moved throughput
    until that executor stopped being the bottleneck. Every other node stays sync `def` (pure in-memory logic,
    per LangGraph's guidance). Detected via `asyncio.iscoroutinefunction(fn)`, not a flag.
    """

    def decorator(fn: F) -> F:
        if asyncio.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(state: Any, *args: Any, **kwargs: Any) -> Any:
                with _node_span(node_name):
                    run_id = state.get("run_id", "-") if isinstance(state, dict) else "-"
                    logger.debug("node_started", extra={"node": node_name, "run_id": run_id})
                    start = time.monotonic()
                    try:
                        result = await fn(state, *args, **kwargs)
                    except GraphBubbleUp:
                        logger.info(
                            "node_paused", extra={"node": node_name, "run_id": run_id}
                        )
                        raise
                    except Exception as exc:
                        logger.warning(
                            "node_failed",
                            extra={
                                "node": node_name,
                                "run_id": run_id,
                                "duration_ms": int((time.monotonic() - start) * 1000),
                                "error_class": type(exc).__name__,
                            },
                        )
                        raise
                    logger.info(
                        "node_completed",
                        extra={
                            "node": node_name,
                            "run_id": _run_id_after(result, run_id),
                            "duration_ms": int((time.monotonic() - start) * 1000),
                        },
                    )
                    return result

            return cast(F, async_wrapper)

        @functools.wraps(fn)
        def wrapper(state: Any, *args: Any, **kwargs: Any) -> Any:
            with _node_span(node_name):
                run_id = state.get("run_id", "-") if isinstance(state, dict) else "-"
                logger.debug("node_started", extra={"node": node_name, "run_id": run_id})
                start = time.monotonic()
                try:
                    result = fn(state, *args, **kwargs)
                except GraphBubbleUp:
                    logger.info(
                        "node_paused", extra={"node": node_name, "run_id": run_id}
                    )
                    raise
                except Exception as exc:
                    logger.warning(
                        "node_failed",
                        extra={
                            "node": node_name,
                            "run_id": run_id,
                            "duration_ms": int((time.monotonic() - start) * 1000),
                            "error_class": type(exc).__name__,
                        },
                    )
                    raise
                logger.info(
                    "node_completed",
                    extra={
                        "node": node_name,
                        "run_id": _run_id_after(result, run_id),
                        "duration_ms": int((time.monotonic() - start) * 1000),
                    },
                )
                return result

        return cast(F, wrapper)

    return decorator


def friendly_tool_error(error: Exception) -> str:
    """Turned into a ToolMessage by ToolNode's handle_tool_errors instead of
    propagating and killing the run — the agent sees this on its next turn.

    `MutatingToolTimedOutError` (app/core/tool_idempotency.py) gets its own
    message: a plain "try a different approach" is actively dangerous
    advice for a mutating/outward tool's soft timeout, since the
    underlying write may well have already committed — "try again" here
    means "retry with a brand new tool_call_id," which is exactly the one
    case nothing keyed on tool_call_id can catch. Steering the agent to
    verify first is the general defense, since it doesn't depend on which
    tool this was.

    ToolNode calls this with only the exception (`handler(e)` —
    `langgraph.prebuilt.tool_node._handle_tool_error`), never the tool
    call itself, which is why this dispatches on the exception's TYPE
    rather than on a tool name/capability lookup.
    """
    if isinstance(error, MutatingToolTimedOutError):
        return (
            f"{error.tool_name} timed out, but its effect may already have been "
            "applied on the far side of that timeout before this failure was "
            "reported. Do NOT blindly call it again with the same arguments — "
            "a retry would run under a brand new call id, invisible to this "
            "app's own duplicate-call detection. First check whether it already "
            "happened, using a read-only tool for this domain (e.g. a status/"
            "list tool), and only retry if it clearly did not."
        )
    if is_store_error(error):
        # The driver's message carries the failing statement ("LINE 1: ... FROM support_tickets t LEFT
        # JOIN support_ti...") and names tables and columns. The model repeats what it is told to the
        # person, so that went to the user's screen (Langfuse trace `e0ca1456`). Only the class goes;
        # the full message stays on the tool's own span for whoever runs the system. And "try a
        # different approach" is wrong advice for a store that rejected a correct request.
        return (
            f"Tool failed ({type(error).__name__}): the data store rejected a valid request, so this is a fault "
            "on the service's side and not in your arguments. Do not retry it or try another query. Tell the "
            "person plainly that this lookup is unavailable right now."
        )
    return f"Tool failed ({type(error).__name__}: {error}). Try a different approach."


# What `bind_tools` puts on a client; `without_tools` takes exactly these back off.
_TOOL_KWARGS = frozenset({"tools", "tool_choice", "parallel_tool_calls", "functions", "function_call"})


def without_tools(llm: ChatModel) -> ChatModel:
    """`llm` with the tool schemas `make_llm` bound taken off, for a call that has no use for tools.

    `make_llm` binds the domain's tools to the one client every node is given. A node that sends a
    single prompt and wants plain text back (the follow-up suggestions, the history summary) used to
    send all of them too: 15 schemas, 2,869 prompt tokens, for a one-sentence prompt (Langfuse trace
    `475b073a`). That is cost on every such call, and a prefix of its own that shares nothing with the
    chat calls', so the server reads it cold: 15 of that turn's 40 seconds, after the answer was done.
    A model offered tools may also answer a follow-up request with a tool call. Any other binding
    (a per-client keyword) is kept; a client that is not a binding is returned unchanged."""
    if not isinstance(llm, RunnableBinding):
        return llm
    kept = {k: v for k, v in llm.kwargs.items() if k not in _TOOL_KWARGS}
    inner = without_tools(llm.bound)
    return inner.bind(**kept) if kept else inner


def make_llm(
    tools: list[BaseTool],
    *,
    model: str = CHAT_MODEL,
    base_url: str = OPENAI_API_BASE,
    api_key: str = OPENAI_API_KEY,
    strict: bool | None = None,
) -> ChatModel:
    # `strict=None` follows TOOL_CALLS_STRICT. The tools are bound as dicts only when strict, so the off position is the
    # exact call this function made before the setting existed.
    use_strict = settings.tool_calls_strict if strict is None else strict
    return chat_models.get().build(
        [strict_tool_schema(t) for t in tools] if use_strict else tools,
        model=model,
        base_url=base_url,
        api_key=api_key,
    )
