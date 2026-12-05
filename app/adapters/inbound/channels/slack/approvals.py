"""Approving a paused action from Slack buttons (specs/030; docs/CHANNEL_PATTERNS.md 139). This module is the STATE; the flow that uses it is `Bot` in
app/adapters/inbound/channels/slack/bot.py, and the words are `approval_text.render`.

What makes a button safe to put in a chat (constitution Principle II is non-negotiable, so each line below is a test). They are Telegram's rules (CHANNEL_PATTERNS.md 92) with
one difference: the conversation here is NOT the channel's. It was started somewhere else (the web page, the CLI, Telegram), so Slack only ever answers a pause that a person
could have answered where it began.

- **A click is the only thing that approves.** Nothing resumes a conversation but `POST /chat/resume` through the front door, as the account the Slack user linked, after
  a click. There is no timeout that approves and no default.
- **Only the person the pause belongs to counts.** The record names the Slack user it was shown to AND the account that user was linked to when it was shown. A click by
  anyone else (the message is a direct message, but a forwarded one is not a private one) does nothing, and so does a click after the Slack user linked another account.
  The API repeats the check for the signed-in account (`/chat/resume` is a 404 for anyone but the conversation's owner).
- **One decision.** The first click claims the approval (`SET NX`); a second click or a redelivered request finds the claim and does nothing. A claim whose resume the
  door refused is released, so the person can click again.
- **It expires, and expiry never acts.** The record lives `SLACK_APPROVAL_TTL_SECONDS`. A click after that only says so. Nothing is cancelled: the pause stays where it is
  and can still be answered in the chat.
- **The button carries a random token, not the decision's subject.** What is being approved is looked up here.
- **One message per pause.** A pause announced twice (a worker's hint and the person's own command) is shown once while the first message is live.
"""
import json
import secrets
from dataclasses import asdict, dataclass

import redis.asyncio as redis

_CLAIM_SECONDS = 600


@dataclass(frozen=True)
class Pending:
    token: str
    user_id: str  # the Slack user it was shown to
    principal: str  # the account that user was linked to at the time (the pause's owner)
    thread_id: str
    domain: str
    approval_id: str | None  # the pause these buttons answer: a click after another has replaced it approves nothing (specs/025)
    text: str  # what the message said, so a refused resume can put the same message (and buttons) back
    channel: str | None = None  # the direct message that carries the buttons, known after it was sent
    ts: str | None = None


class ApprovalStore:
    def __init__(self, client: redis.Redis, *, ttl_seconds: int) -> None:
        self._redis = client
        self._ttl = ttl_seconds

    @staticmethod
    def _record(token: str) -> str:
        return f"slack:approval:{token}"

    @staticmethod
    def _claim(token: str) -> str:
        return f"slack:approval-claim:{token}"

    @staticmethod
    def _shown(user_id: str, thread_id: str, approval_id: str | None) -> str:
        return f"slack:approval-shown:{user_id}:{thread_id}:{approval_id or ''}"

    async def create(self, *, user_id: str, principal: str, thread_id: str, domain: str, approval_id: str | None, text: str) -> Pending | None:
        """A new approval, or None when this pause is already shown to this person and that message is still live."""
        token = secrets.token_urlsafe(16)
        if not await self._redis.set(self._shown(user_id, thread_id, approval_id), token, ex=self._ttl, nx=True):
            return None
        pending = Pending(token, user_id, principal, thread_id, domain, approval_id, text)
        await self._save(pending)
        return pending

    async def _save(self, pending: Pending) -> None:
        await self._redis.set(self._record(pending.token), json.dumps(asdict(pending)), ex=self._ttl)

    async def attach_message(self, pending: Pending, channel: str, ts: str) -> Pending:
        """Remember which message carries the buttons (known only after it was sent). The record keeps its original lifetime."""
        updated = Pending(**{**asdict(pending), "channel": channel, "ts": ts})
        ttl = await self._redis.ttl(self._record(pending.token))
        await self._redis.set(self._record(pending.token), json.dumps(asdict(updated)), ex=ttl if ttl > 0 else self._ttl)
        return updated

    async def get(self, token: str) -> Pending | None:
        raw = await self._redis.get(self._record(token))
        if raw is None:
            return None
        try:
            return Pending(**json.loads(raw))
        except (ValueError, TypeError):
            return None

    async def claim(self, token: str) -> bool:
        """True for exactly one caller per approval."""
        return bool(await self._redis.set(self._claim(token), "1", ex=_CLAIM_SECONDS, nx=True))

    async def release(self, token: str) -> None:
        await self._redis.delete(self._claim(token))

    async def forget(self, pending: Pending) -> None:
        """The message could not be shown: nothing is left that a click could find, and the pause may be announced again."""
        await self._redis.delete(self._record(pending.token), self._shown(pending.user_id, pending.thread_id, pending.approval_id))

    async def finish(self, pending: Pending) -> None:
        """The decision was applied: forget the approval. The claim and the shown-marker stay until they expire, so a late duplicate click finds the claim taken and the
        same pause is not announced again."""
        await self._redis.delete(self._record(pending.token))
