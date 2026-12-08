"""Who of a tenant reads its notices (specs/034, Part 4; docs/CHANNEL_PATTERNS.md 161).

A notice is what the team channel told the tenant (`TeamChannel.post`'s notices sink). It is the team's, so it is read by the people the operator made the team: someone who
holds a role (reader or approver) in a domain declared shared or open to system runs reads that domain's notices and the tenant's own (no domain: the mailbox's alerts and
digest). Anyone else reads none, the same default-deny as the shared conversations (`app/core/session_access.py`).
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from app.agent.runtime.sessions import access_rules
from app.core.security import SecurityCtx, roles_of, valid_ctx
from app.ports.outbound.notices import notice_store

NOTICE_LIST_LIMIT = 50


def notice_domains(ctx: SecurityCtx) -> list[str]:
    """The domains whose notices the caller reads: where the operator shares conversations AND the caller holds a role there. Empty: no notice at all."""
    rules, roles = access_rules(), roles_of(ctx)
    return sorted(d for d in rules.domains | rules.flagged_domains if rules.may_share(d) and rules.standing(d, roles) != "none")


async def list_notices(ctx: SecurityCtx | None, limit: int = NOTICE_LIST_LIMIT) -> list[dict[str, Any]]:
    if not valid_ctx(ctx):
        return []
    domains = notice_domains(ctx)
    if not domains:
        return []
    return [asdict(n) for n in await notice_store.get().list_for(ctx["tenant"], domains, limit)]
