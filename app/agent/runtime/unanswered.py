"""The questions an assistant could not answer, for the people who keep its documents (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 222). Each one shows a gap in the knowledge base.

A finished turn is judged from its own messages, with no model call. It counts when documents were asked and either the answer says it does not have it, or every search came
back empty and nothing else answered. A person's "not helpful" counts too. Only in a domain the operator named, never for a system run (nobody asked), and never raising: a
question left off the list is a small loss, an answer that does not arrive is not. The pure rules (who reads it, how wordings merge) are `app/core/unanswered.py`.
"""
import asyncio
import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from app.agent.graph.messages import (
    current_turn_messages,
    human_text,
    is_retry_artifact,
    is_user_message,
)
from app.agent.graph.output_guardrails import says_it_does_not_know
from app.agent.graph.state import AgentGraph
from app.agent.runtime.transcript import text_content
from app.agent.tools.builtin import NOTHING_FOUND
from app.core import metrics
from app.core.config import settings
from app.core.security import SecurityCtx
from app.core.system_runs import THREAD_PREFIX
from app.core.unanswered import (
    OpenQuestion,
    cleaned,
    kept_domains,
    merged,
    question_key,
)
from app.ports.outbound.domains import domain_catalog
from app.ports.outbound.unanswered import Reason, unanswered_store

logger = logging.getLogger(__name__)

SEARCH = "search_docs"
# Read-only tools whose result is not an answer by itself: a playbook, a question back to the person, a specialist (which searches the same documents).
_NOT_AN_ANSWER = frozenset({SEARCH, "skill_search", "use_skill", "ask_clarification", "run_subagent"})
KEEP_TIMEOUT_SECONDS = 2.0
# Wordings read for one list. The merge compares them pairwise, so this bounds it: 300 is a few milliseconds.
LIST_WORDINGS = 300


def why_unanswered(values: Mapping[str, Any], *, prefetched: bool, reads: frozenset[str]) -> Reason | None:
    """Why the turn that ended in this state left its question unanswered, or None. `prefetched`: the domain searches its documents before every turn. `reads`: its
    `read_only` tools."""
    turn = current_turn_messages(values.get("messages") or [])
    if not turn or not is_user_message(turn[0]) or values.get("moderation_blocked"):
        return None
    results = [m for m in turn if isinstance(m, ToolMessage)]
    searches = [str(m.content) for m in results if m.name == SEARCH and m.status != "error"]
    if not prefetched and not searches:
        return None  # its documents were never asked, so the gap is not theirs
    found = [text for text in searches if not text.startswith(NOTHING_FOUND)]
    answered_by_a_tool = any(m.name in reads - _NOT_AN_ANSWER and m.status != "error" for m in results)
    answer = turn[-1]
    if not isinstance(answer, AIMessage) or answer.tool_calls:
        return None
    # An answer taken back because the pre-fetched passages lacked the point had passages (`context_gap`), though the state no longer lists them.
    taken_back = any(is_retry_artifact(m) and isinstance(m, AIMessage) and says_it_does_not_know(text_content(m.content)) for m in turn)
    if says_it_does_not_know(text_content(answer.content)) and (searches or not answered_by_a_tool):
        return "incomplete" if found or taken_back or values.get("citations") else "nothing_found"
    if searches and not found and not answered_by_a_tool and not values.get("used_citations"):
        return "nothing_found"
    return None


def _searched_for(turn: Sequence[BaseMessage]) -> str | None:
    """The last words the model searched the documents with: what a follow-up question ("and for Basic?") was about."""
    for message in reversed(turn):
        for call in reversed(message.tool_calls if isinstance(message, AIMessage) else []):
            if call["name"] == SEARCH and call["args"].get("query"):
                return cleaned(str(call["args"]["query"]))
    return None


async def _keep(ctx: SecurityCtx, thread_id: str, message_id: str, domain: str, turn: Sequence[BaseMessage], reason: Reason) -> None:
    question, searched_for = cleaned(human_text(turn[0])), _searched_for(turn)
    key = question_key(question)
    if not key:
        # "And why is that?" names nothing. What the model searched for does, when it searched.
        question, key = searched_for or "", question_key(searched_for or "")
    if not key:
        return
    is_new = await unanswered_store.get().record(
        tenant=ctx["tenant"],
        principal=ctx["principal"],
        domain=domain,
        thread_id=thread_id,
        message_id=message_id,
        question=question,
        key=key,
        searched_for=searched_for if searched_for != question else None,
        reason=reason,
        keep_days=settings.unanswered_question_days,
    )
    if is_new:
        metrics.agent_unanswered_questions_total.labels(domain=domain, reason=reason).inc()


def _is_kept(domain: str, thread_id: str) -> bool:
    return domain in kept_domains(settings) and not thread_id.startswith(THREAD_PREFIX)


def _lost(op: str, exc: Exception) -> None:
    metrics.agent_unanswered_questions_failed_total.labels(op=op).inc()
    logger.warning("unanswered_question_not_kept", extra={"op": op, "error_class": type(exc).__name__})  # never the question


async def note_turn(graph: AgentGraph, cfg: Any, ctx: SecurityCtx, thread_id: str, domain: str, event: Mapping[str, Any]) -> None:
    """Keeps the question of a turn that ended on `event`, when it was left unanswered. Never raises. Costs a read of the finished checkpoint, in a named domain only."""
    message_id = event.get("message_id")
    if event["type"] != "done" or not message_id or not _is_kept(domain, thread_id):
        return
    try:
        async with asyncio.timeout(KEEP_TIMEOUT_SECONDS):
            manifest, plugin = domain_catalog.get().resolve(domain)
            reads = frozenset(name for name, tier in plugin.tool_capabilities().items() if tier == "read_only")
            values = (await graph.aget_state(cfg)).values
            reason = why_unanswered(values, prefetched=manifest.prefetch == "always", reads=reads)
            if reason is not None:
                await _keep(ctx, thread_id, message_id, domain, current_turn_messages(values["messages"]), reason)
    except Exception as exc:  # noqa: BLE001 - the list is extra: the turn's answer must still reach the person
        _lost("turn", exc)


async def note_rating(ctx: SecurityCtx, thread_id: str, domain: str, message_id: str, rating: str, before: Sequence[BaseMessage]) -> None:
    """A person rated an answer of their own conversation; `before` is the conversation up to and with it. Down keeps its question, up takes back what a down kept. Never
    raises. Not for a domain that reads no documents: what was wrong there is no gap in them."""
    if not _is_kept(domain, thread_id):
        return
    try:
        if rating == "up":
            await unanswered_store.get().withdraw(ctx["tenant"], thread_id, message_id)
            return
        _, plugin = domain_catalog.get().resolve(domain)
        turn = current_turn_messages(list(before))
        if SEARCH in plugin.tool_capabilities() and turn and is_user_message(turn[0]):
            await _keep(ctx, thread_id, message_id, domain, turn, "not_helpful")
    except Exception as exc:  # noqa: BLE001 - the rating itself is already stored
        _lost("rating", exc)


async def open_questions(ctx: SecurityCtx, domains: Sequence[str]) -> list[OpenQuestion]:
    """The tenant's open questions of these domains, merged, the most asked first. `domains` are the caller's (`readable_domains`)."""
    return merged(await unanswered_store.get().list_open(ctx["tenant"], domains, settings.unanswered_question_days, LIST_WORDINGS))


async def settle(ctx: SecurityCtx, domain: str, keys: Sequence[str], until: datetime, *, settled: bool) -> int:
    """`domain` is one of the caller's (`readable_domains`), checked before this."""
    changed = await unanswered_store.get().settle(ctx["tenant"], domain, keys, until, settled=settled)
    logger.info("unanswered_questions_settled", extra={"domain": domain, "settled": settled, "rows": changed})
    return changed
