"""Notices (specs/034, Part 4; docs/CHANNEL_PATTERNS.md 161): what the team channel told a tenant, kept so the web client can show it beside "Needs you".

One more sink of `TeamChannel.post`, so every post that names a tenant is one (the mail watcher's alerts and digest, a team run waiting or cancelled, escalations,
handoffs, incidents) and a later kind gets it for free. `team_notices` (postgres-init/36-team-notices.sql). Every method takes the tenant and filters on it inside the
statement (constitution Principle I); who of the tenant may read which is the API's (`app/agent/runtime/notices.py`), default-deny.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from app.ports.slot import Slot

Severity = Literal["info", "critical"]
KEEP_DAYS = 30


@dataclass(frozen=True)
class Notice:
    id: int
    domain: str | None  # None: the tenant's own, not one domain's (the mailbox's alerts and digest)
    channel: str
    severity: Severity
    text: str
    thread_id: str | None  # the conversation it is about, when it is about one
    created_at: datetime


class NoticeStore(Protocol):
    async def record(self, tenant: str, domain: str | None, channel: str, severity: Severity, text: str, thread_id: str | None) -> None:
        """Keeps one notice, and forgets the tenant's notices older than `KEEP_DAYS`. Raises when the store cannot be reached: the caller (a sink that never raises) counts it."""
        ...

    async def list_for(self, tenant: str, domains: Sequence[str], limit: int) -> list[Notice]:
        """The tenant's notices of these domains and the ones of no domain, critical first, then newest first. `domains` empty: none at all (the caller holds no role)."""
        ...


notice_store: Slot[NoticeStore] = Slot("notice_store", NoticeStore)
