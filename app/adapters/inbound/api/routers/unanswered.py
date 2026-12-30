"""`/v1/unanswered-questions`: what people asked and the documents did not answer, for the people who keep them (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 222).

Who may read is `app/core/unanswered.py`'s `readable_domains`, default-deny: a knowledge editor, in the domains the operator named and the caller may open. A question is kept
only by a finished turn or a rating.
"""
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException

from app.adapters.inbound.api.deps import get_ctx, openable_domains
from app.adapters.inbound.api.schemas import (
    UnansweredQuestion,
    UnansweredQuestionList,
    UnansweredQuestionSettle,
    UnansweredQuestionSettled,
)
from app.agent.runtime import unanswered
from app.core.config import settings
from app.core.knowledge_access import KNOWLEDGE_EDITOR_ONLY
from app.core.security import SecurityCtx
from app.core.unanswered import readable_domains

router = APIRouter(tags=["knowledge"])


def _domains(ctx: SecurityCtx) -> list[str]:
    return readable_domains(ctx, openable_domains(ctx), settings)


@router.get("/v1/unanswered-questions", response_model=UnansweredQuestionList)
async def list_unanswered_questions(ctx: SecurityCtx = Depends(get_ctx)) -> UnansweredQuestionList:
    """The tenant's questions its documents did not answer and nobody settled, merged by wording, the most asked first. Only for a knowledge editor
    (`KNOWLEDGE_EDITOR_ROLES`) and only from the domains the operator named (`UNANSWERED_QUESTION_DOMAINS`); anyone else gets `can_read` false and no question."""
    domains = _domains(ctx)
    questions = await unanswered.open_questions(ctx, domains) if domains else []
    return UnansweredQuestionList(can_read=bool(domains), questions=[UnansweredQuestion(**asdict(q)) for q in questions])


@router.post("/v1/unanswered-questions/settle", response_model=UnansweredQuestionSettled, responses={403: {"description": "Not a knowledge editor, or not a domain whose questions they read."}})
async def settle_unanswered_question(body: UnansweredQuestionSettle, ctx: SecurityCtx = Depends(get_ctx)) -> UnansweredQuestionSettled:
    """Take a question off the list, or put back one taken off by mistake. It changes the list only, no document and no conversation. Asked again later, the question comes
    back by itself."""
    if body.domain not in _domains(ctx):
        raise HTTPException(403, KNOWLEDGE_EDITOR_ONLY)
    return UnansweredQuestionSettled(changed=await unanswered.settle(ctx, body.domain, body.keys, body.until, settled=body.settled))
