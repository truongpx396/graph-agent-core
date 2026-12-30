"""A person rates one answer (PRODUCTION_REVIEW.md R28; RUNTIME_PATTERNS.md 129).

There was a strong OFFLINE tier (`make eval`, promptfoo, the model evaluation harness) and nothing from production. A thumbs up or down, with an optional comment, is the
cheapest signal a person can give. It is advisory, as Constitution Principle VII says of every judged signal: it is counted (`agent_feedback_total{rating}`), stored, and
put on the answer's Langfuse trace as the `user-feedback` score for a reviewer to read, and nothing the agent does ever depends on it.

The caller must own the conversation (`sessions.session_belongs_to`, the same boundary as every route about a thread), so a person cannot rate, or probe for, another
person's conversation: it reads as not found. WHICH trace is scored is never the caller's to say: it is the one noted on the answer in the caller's own conversation
(`messages.ANSWER_TRACE_KEY`), or a person could put a score on anyone's trace. The comment is never logged: it is free text from a person and may say anything. It goes
to Langfuse with its secrets scrubbed, beside a trace that already holds the conversation.
"""
import hashlib
import logging
from typing import Literal

from langchain_core.messages import BaseMessage

from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.agent.runtime import core as runtime_module
from app.agent.runtime import sessions, unanswered
from app.agent.runtime.transcript import answer_id, visible_messages
from app.core import llm_tracing, metrics
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx, valid_ctx
from app.ports.outbound.feedback import feedback_store

logger = logging.getLogger(__name__)

COMMENT_MAX_CHARS = 1000
SCORE_NAME = "user-feedback"
_BY_ID = "id:"


def answer_ref(*, message_id: str | None = None, message_index: int | None, request_id: str | None) -> str:
    """What identifies the answer: its own id, else its place in the transcript, else the request that made it. Exactly one is used, the most stable one given.
    A place moves when older messages are compacted away, so one that can still be looked up is turned into the id (`record_answer_feedback`)."""
    if message_id:
        return f"{_BY_ID}{message_id}"
    if message_index is not None:
        return f"message:{message_index}"
    if request_id:
        return f"request:{request_id}"
    raise ValueError("an answer is identified by its message_id, its message_index or its request_id")


async def _find_answer(thread_id: str, message_id: str | None, message_index: int | None) -> tuple[str, str | None, list[BaseMessage]] | None:
    """`(message id, trace id, the conversation up to and with it)` of the answer named, from the conversation itself. None when there is no such answer, or the conversation cannot be read: the rating
    is still kept, it only reaches no trace. The caller's ownership of `thread_id` is checked before this: a checkpoint carries no owner."""
    if message_id is None and message_index is None:
        return None
    try:
        graph = await runtime_module.init_graph_async()
        state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
    except Exception as exc:  # noqa: BLE001 - the trace score is extra: a rating must be kept even when the conversation cannot be read
        metrics.agent_feedback_trace_total.labels(outcome="lookup_failed").inc()
        logger.warning("feedback_answer_lookup_failed", extra={"error_class": type(exc).__name__})
        return None
    stored = state.values.get("messages", [])
    for position, (_, _, message) in enumerate(visible_messages(stored)):
        if message.id == message_id if message_id is not None else position == message_index:
            found = answer_id(message)
            return (found, message.additional_kwargs.get(ANSWER_TRACE_KEY), stored[: stored.index(message) + 1]) if found else None
    return None


def _score_the_trace(ctx: SecurityCtx, thread_id: str, ref: str, trace_id: str | None, rating: str, comment: str | None) -> None:
    client = llm_tracing.get_langfuse() if trace_id else None
    # Without keys the SDK still makes traces with ids, and silently drops what it is given: not "queued".
    if client is None or not getattr(client, "enabled", True):
        metrics.agent_feedback_trace_total.labels(outcome="no_trace").inc()
        return
    # One score per person and answer, as there is one row: its id is made from the row's key, so changing a rating replaces it. Hashed: no name leaves.
    key = "\x00".join((ctx["tenant"], ctx["principal"], thread_id, ref))
    # Queued, and the installed SDK catches everything inside it. The comment is "" and not None when there is none: a v2 server KEEPS the old comment of a score
    # that is sent again without one (checked on 2.95.11).
    client.score(
        id=f"feedback-{hashlib.sha256(key.encode()).hexdigest()[:32]}",
        trace_id=trace_id,
        name=SCORE_NAME,
        value=1.0 if rating == "up" else 0.0,
        data_type="BOOLEAN",
        comment=scrub(comment) if comment else "",
    )
    metrics.agent_feedback_trace_total.labels(outcome="queued").inc()


async def record_answer_feedback(
    ctx: SecurityCtx | None,
    thread_id: str,
    domain: str,
    *,
    rating: Literal["up", "down"],
    comment: str | None = None,
    request_id: str | None = None,
    message_index: int | None = None,
    message_id: str | None = None,
) -> bool:
    """Stores the rating and scores the answer's trace with it. `False` when the caller does not own the conversation (or the context is invalid): not found, and
    nothing is written. Raises `ValueError` when the answer is not identified. A second rating of the same answer by the same person replaces the first, there and on
    the trace, and is not counted again."""
    ref = answer_ref(message_id=message_id, message_index=message_index, request_id=request_id)
    if not valid_ctx(ctx) or not await sessions.session_belongs_to(ctx, thread_id, domain):
        return False
    found = await _find_answer(thread_id, message_id, message_index)
    if found is not None:
        ref = f"{_BY_ID}{found[0]}"
    text = (comment or "").strip()[:COMMENT_MAX_CHARS] or None
    is_new = await feedback_store.get().record(
        tenant=ctx["tenant"],
        principal=ctx["principal"],
        domain=domain,
        thread_id=thread_id,
        answer_ref=ref,
        rating=rating,
        comment=text,
        request_id=request_id,
    )
    if is_new:
        metrics.agent_feedback_total.labels(rating=rating).inc()
    _score_the_trace(ctx, thread_id, ref, found[1] if found else None, rating, text)
    if found is not None:
        await unanswered.note_rating(ctx, thread_id, domain, found[0], rating, found[2])
    return True


async def ratings_by_message(ctx: SecurityCtx, thread_id: str) -> dict[str, str]:
    """This person's ratings in one conversation, `{message_id: "up"|"down"}`, so a reopened conversation shows them. Empty when they cannot be read: the
    conversation itself must still load. Ownership is the caller's to check first."""
    try:
        ratings = await feedback_store.get().ratings(ctx["tenant"], ctx["principal"], thread_id)
    except Exception as exc:  # noqa: BLE001 - a thumb not shown as pressed is a small loss; a conversation that will not open is not
        metrics.agent_feedback_ratings_unread_total.inc()
        logger.warning("feedback_ratings_unread", extra={"error_class": type(exc).__name__})
        return {}
    return {ref.removeprefix(_BY_ID): rating for ref, rating in ratings.items() if ref.startswith(_BY_ID)}
