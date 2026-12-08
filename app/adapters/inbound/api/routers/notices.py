"""`GET /v1/notices` — what the team channel told the caller's tenant, for the web client's Notices region (specs/034, Part 4; docs/CHANNEL_PATTERNS.md 161).

The audience is `app/agent/runtime/notices.py`'s: a person with a role in one of the operator's team domains, default-deny. Read-only; a notice is written only by the
team channel.
"""
from fastapi import APIRouter, Depends

from app.adapters.inbound.api.deps import get_ctx
from app.adapters.inbound.api.schemas import NoticeList
from app.agent.runtime import notices
from app.core.security import SecurityCtx

router = APIRouter(tags=["notices"])


@router.get("/v1/notices", response_model=NoticeList)
async def list_notices(ctx: SecurityCtx = Depends(get_ctx)) -> NoticeList:
    """The tenant's recent notices the caller may read, critical first, then newest first: the mail watcher's alerts and digest, a system run waiting or cancelled, an
    escalation, a handoff, an incident. Kept 30 days. Empty for a person who holds no role in a team domain, and when the operator declared none."""
    return NoticeList(notices=await notices.list_notices(ctx))  # type: ignore[arg-type]  # pydantic validates the dicts into Notice at the boundary
