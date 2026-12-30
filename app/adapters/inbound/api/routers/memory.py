"""`/chat/sessions/{thread_id}/memory-suggestions`: facts worth remembering from a conversation, for its owner to accept or not (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 223).

Only the conversation's owner: a teammate who may read a shared one gets the same 404 as for one that is not there. A memory belongs to one person, and so does the question.
"""
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Response

from app.adapters.inbound.api.deps import get_ctx, get_domain
from app.adapters.inbound.api.schemas import (
    MemorySuggestion,
    MemorySuggestionAnswer,
    MemorySuggestionList,
)
from app.agent.runtime import memory_suggestions, sessions
from app.core.security import SecurityCtx

router = APIRouter(tags=["sessions"], responses={404: {"description": "No such session for the caller (another person's session reads the same as an unknown one)."}})
URL = "/chat/sessions/{thread_id}/memory-suggestions"


async def _own(thread_id: str, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> SecurityCtx:
    if not await sessions.session_belongs_to(ctx, thread_id, domain):
        raise HTTPException(404, "session not found")
    return ctx


async def _open(ctx: SecurityCtx, thread_id: str, domain: str) -> MemorySuggestionList:
    return MemorySuggestionList(suggestions=[MemorySuggestion(**asdict(s)) for s in await memory_suggestions.open_suggestions(ctx, thread_id, domain)])


@router.get(URL, response_model=MemorySuggestionList)
async def list_memory_suggestions(thread_id: str, ctx: SecurityCtx = Depends(_own), domain: str = Depends(get_domain)) -> MemorySuggestionList:
    """The facts suggested in one of the caller's own conversations that they have not answered. Reads only: no model is asked."""
    return await _open(ctx, thread_id, domain)


@router.post(URL, response_model=MemorySuggestionList)
async def look_for_memory_suggestions(thread_id: str, ctx: SecurityCtx = Depends(_own), domain: str = Depends(get_domain)) -> MemorySuggestionList:
    """Read what the caller wrote in this conversation since the last time and suggest what is worth remembering, then answer as the GET does. Send it once the person has paused.
    It asks a model at most once every ten minutes per conversation, only in a domain the operator named (`suggests_memories` in the runtime card), and never fails for having
    found nothing. Nothing is remembered by it."""
    await memory_suggestions.look(ctx, thread_id, domain)
    return await _open(ctx, thread_id, domain)


@router.post(URL + "/{suggestion_id}", status_code=204, response_class=Response)
async def answer_memory_suggestion(thread_id: str, suggestion_id: str, body: MemorySuggestionAnswer, ctx: SecurityCtx = Depends(_own)) -> Response:
    """The caller's answer to one suggestion. `remember: true` saves exactly the fact shown as their own memory, which later conversations recall; `false` declines it, or takes it back
    when it was saved. Repeating an answer changes nothing."""
    if not await memory_suggestions.answer(ctx, thread_id, suggestion_id, remember=body.remember):
        raise HTTPException(404, "suggestion not found")
    return Response(status_code=204)
