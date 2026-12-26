"""What is waiting for a person across their conversations (specs/025, pattern 123).

A pause lives in the conversation's checkpoint. The session directory only marks which conversations may have one, so a call reads those and no
others: the marked ones, then any nothing was recorded about, which are read once and recorded. At most `CHAT_APPROVALS_SCAN_LIMIT` per call. Only
conversations the directory says are this person's are ever read (Principle I).
"""
import asyncio
import logging
from typing import Any

from app.agent.runtime import sessions
from app.agent.runtime.stream import get_pending_approval
from app.core.config import CHAT_APPROVALS_SCAN_LIMIT
from app.core.security import SecurityCtx
from app.core.session_access import may_answer

logger = logging.getLogger(__name__)

_CONCURRENT_READS = 5  # each read takes a checkpointer connection: not all of them at once


async def pending_approvals(ctx: SecurityCtx | None, domain: str | None, *, include_shared: bool = False) -> list[dict[str, Any]]:
    """The caller's own pauses in `domain`, or in every domain when it is None; the most recently active conversation first. With `include_shared`, also the pauses of
    other people's conversations in a domain the operator declared shared, when the caller holds an approver role (specs/031): the caller's own, as ever, are not
    repeated. A pause only somebody else may answer is left out, in the caller's own conversations too: this is the list of what waits for THEM."""
    rows = await sessions.waiting_sessions(ctx, domain, CHAT_APPROVALS_SCAN_LIMIT)
    if include_shared:
        rows += await sessions.waiting_shared_sessions(ctx, domain, CHAT_APPROVALS_SCAN_LIMIT)
    rows.sort(key=lambda row: row["last_active_at"], reverse=True)  # the store puts the marked ones first
    gate = asyncio.Semaphore(_CONCURRENT_READS)

    async def waiting(row: dict[str, Any]) -> dict[str, Any] | None:
        async with gate:
            try:
                pause = await get_pending_approval(row["thread_id"])
            except Exception as exc:  # noqa: BLE001 - one conversation that cannot be read must not hide what the others wait for
                logger.warning("pending_approval_unreadable", extra={"error_class": type(exc).__name__})
                return None
            if not row["checked"]:
                await sessions.mark_approval_waiting(ctx, row["thread_id"], waiting=pause is not None, domain=row["domain"], only_unchecked=True)
        if pause is None or not may_answer(ctx["principal"] if ctx else "", pause.get("approvable_by")):
            return None  # nothing waits, or only the owner of the account it would act through may answer it (specs/038 US7)
        return {
            "thread_id": row["thread_id"],
            "session_title": row["title"],
            "domain": row["domain"],
            "approval_id": pause.get("approval_id"),
            "items": pause.get("items", []),
            "resumable": pause["resumable"],
            "requested_at": pause.get("requested_at"),
            "shared": bool(row.get("shared")),
        }

    found = await asyncio.gather(*(waiting(row) for row in rows))
    return [pause for pause in found if pause is not None]
