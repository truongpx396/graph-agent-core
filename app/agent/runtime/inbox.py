"""What is waiting for a person across their conversations (specs/025, pattern 123).

A pause lives in the conversation's checkpoint, not in the session directory, so the person's most recently active conversations are each asked.
Bounded by `CHAT_APPROVALS_SCAN_LIMIT`: a pause behind that many newer conversations is not listed, and is still there when its conversation is
opened. Only conversations the session directory says are this person's are ever read (Principle I).
"""
import asyncio
import logging
from typing import Any

from app.agent.runtime import sessions
from app.agent.runtime.stream import get_pending_approval
from app.core.config import CHAT_APPROVALS_SCAN_LIMIT
from app.core.security import SecurityCtx

logger = logging.getLogger(__name__)

_CONCURRENT_READS = 5  # each read takes a checkpointer connection: not all of them at once


async def pending_approvals(ctx: SecurityCtx | None, domain: str | None) -> list[dict[str, Any]]:
    """The caller's own pauses in `domain`, or in every domain when it is None; the most recently active conversation first."""
    rows = (await sessions.list_sessions(ctx, domain))[:CHAT_APPROVALS_SCAN_LIMIT]
    gate = asyncio.Semaphore(_CONCURRENT_READS)

    async def waiting(row: dict[str, Any]) -> dict[str, Any] | None:
        async with gate:
            try:
                pause = await get_pending_approval(row["thread_id"])
            except Exception as exc:  # noqa: BLE001 - one conversation that cannot be read must not hide what the others wait for
                logger.warning("pending_approval_unreadable", extra={"error_class": type(exc).__name__})
                return None
        if pause is None:
            return None
        return {
            "thread_id": row["thread_id"],
            "session_title": row["title"],
            "domain": row.get("domain") or domain,
            "approval_id": pause.get("approval_id"),
            "items": pause.get("items", []),
            "resumable": pause["resumable"],
            "requested_at": pause.get("requested_at"),
        }

    found = await asyncio.gather(*(waiting(row) for row in rows))
    return [pause for pause in found if pause is not None]
