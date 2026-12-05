"""The Redis mechanics of an approval hint, for BOTH ends (specs/030; `app/ports/outbound/approval_hints.py`): the worker's adapter pushes, a channel's bot takes.

A list per TENANT, not one for everybody: a bot serves one tenant (`SLACK_TENANT`) and reads only that list, so it can never be handed another tenant's person
(Principle I at the key, not only at the check). The list is bounded and expires: a hint nobody listens for must not grow Redis, and a stale one is worthless (the
pause is looked up again when the hint is read). It is a queue of ids, so taking a hint removes it: a crash between taking it and telling the person loses that one
notification, and the person can still ask for what waits (`/agent approvals`) or answer in the chat. That is the price of keeping this a plain list.

It lives here, in `app/platform/`, because the driven side (the worker's adapter) and the driving side (a channel's bot) must agree on the key and the shape, and neither
side may import the other (`tests/core/test_architecture_layers.py`).
"""
import json
from typing import Any

import redis.asyncio as redis

MAX_HINTS = 500
HINT_TTL_SECONDS = 3600


def hints_key(tenant: str) -> str:
    return f"approval:hints:{tenant}"


async def push_hint(client: redis.Redis, tenant: str, *, principal: str, thread_id: str, domain: str) -> None:
    key = hints_key(tenant)
    pipe = client.pipeline(transaction=True)
    pipe.lpush(key, json.dumps({"principal": principal, "thread_id": thread_id, "domain": domain}))
    pipe.ltrim(key, 0, MAX_HINTS - 1)  # the newest are kept: an older hint is the one that has most likely been answered
    pipe.expire(key, HINT_TTL_SECONDS)
    await pipe.execute()


async def take_hint(client: redis.Redis, tenant: str, *, timeout_seconds: int) -> dict[str, Any] | None:
    """The oldest hint for this tenant, waiting up to `timeout_seconds` for one; None when none came or the one found was not a hint."""
    popped = await client.brpop([hints_key(tenant)], timeout=timeout_seconds)
    if not popped:
        return None
    try:
        hint = json.loads(popped[1])
    except (ValueError, TypeError):
        return None
    if not isinstance(hint, dict) or not all(isinstance(hint.get(key), str) and hint[key] for key in ("principal", "thread_id", "domain")):
        return None
    return hint
