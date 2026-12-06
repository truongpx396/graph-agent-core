"""Linking a Slack user to an account (specs/030), the way Telegram does it (specs/021 FR-008; docs/CHANNEL_PATTERNS.md 94): the person proves who they are at the
authorization server, in their own browser, and the bot then acts for THAT account when they click in Slack. Slack proves only which Slack user is asking (a signed
request), never who the human is; the account is whatever the person signs in as.

    `/agent login`  ->  bot: a one-time `state` (+ PKCE) bound to this Slack user, sent as a button only they can see
    browser         ->  the authorization server's own login page (the bot never sees a password)
    redirect        ->  the bot's /slack/link/callback: exchanges the code with the verifier, then SHOWS "link Slack user X to account Y?"
    confirm         ->  the person presses the button on that page: the link is saved

Why each step is there (all of them are tests, as Telegram's):
- **`state` is single use, short lived and bound to the Slack user that asked** (`getdel`), so a replayed or guessed callback binds nothing.
- **The confirmation page exists because of one attack:** someone sends THEIR login link to a victim; without a question the attacker's Slack user would be bound to the
  victim's account. The page names the Slack user and the account, so the victim can see it is not theirs.
- **Only a refresh token is kept, sealed with a Fernet key** (`SLACK_LINK_KEY`). Every use refreshes it into a new access token and the door verifies THAT token, so what
  the person may do is whatever the authorization server says today, and a disabled person is cut off at the next refresh. The tenant comes from the token (`owner`), never
  from the callback's query: another tenant's account is refused.
- **A reverse index (account -> Slack users)** lets a pause that a worker announces reach the people who linked that account. It names no secret.

This is a second copy of what `telegram/link.py` does for Telegram, with Slack's identifiers: the two differ in who asks (a string id, not a number), where the button goes and the
metric, and a shared base would have meant changing a working channel inside a feature that adds another. A third channel is the time to extract it.
"""
import asyncio
import json
import logging
import secrets
from dataclasses import dataclass
from typing import Any

import httpx
import redis.asyncio as redis
from cryptography.fernet import Fernet, InvalidToken

from app.adapters.inbound.channels import oauth
from app.adapters.inbound.channels.oauth import SignInRefusedError, Tokens
from app.adapters.inbound.channels.slack.api import SlackApi, section
from app.core import metrics
from app.core.config import settings

logger = logging.getLogger(__name__)

CALLBACK_PATH = "/slack/link/callback"
CONFIRM_PATH = "/slack/link/confirm"
_CONFIRM_SECONDS = 300


def check_settings() -> None:
    """Refuse to start a bot that cannot complete a link, the way the API refuses to start without its keys."""
    problems = []
    base = settings.slack_public_url.strip()
    local = base.startswith(("http://localhost", "http://127.0.0.1"))
    if not (base.startswith("https://") or local):
        problems.append("SLACK_PUBLIC_URL must be the bot's public https:// address (http://localhost is accepted for development)")
    try:
        Fernet(settings.slack_link_key.encode())
    except (ValueError, TypeError):
        problems.append('SLACK_LINK_KEY must be a Fernet key: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"')
    if not settings.web_auth_issuer.strip():
        problems.append("WEB_AUTH_ISSUER is not set: linking signs people in at the authorization server")
    if problems:
        raise SystemExit("The Slack bot cannot link accounts: " + "; ".join(problems))


def tenant() -> str:
    return settings.slack_tenant.strip() or settings.default_tenant


def _client_id() -> str:
    return f"api-{tenant()}"


def redirect_uri() -> str:
    return settings.slack_public_url.strip().rstrip("/") + CALLBACK_PATH


class LinkStore:
    """Redis, with everything sealed: a state holds a PKCE verifier and a link holds a refresh token."""

    def __init__(self, client: redis.Redis, key: str) -> None:
        self._redis = client
        self._fernet = Fernet(key.encode())

    def _seal(self, payload: dict[str, Any]) -> str:
        return self._fernet.encrypt(json.dumps(payload).encode()).decode()

    def _open(self, raw: str | bytes | None) -> dict[str, Any] | None:
        if raw is None:
            return None
        try:
            opened = json.loads(self._fernet.decrypt(raw.encode() if isinstance(raw, str) else raw))
        except (InvalidToken, ValueError):
            return None  # tampered with, or sealed with another key: it is as good as absent
        return opened if isinstance(opened, dict) else None

    async def begin(self, user_id: str, name: str) -> tuple[str, str]:
        """(state, PKCE challenge) of a login for this Slack user."""
        state = secrets.token_urlsafe(24)
        verifier, challenge = oauth.pkce_pair()
        await self._redis.set(f"slack:link:state:{state}", self._seal({"user_id": user_id, "name": name, "verifier": verifier}), ex=settings.slack_link_state_ttl_seconds)
        return state, challenge

    async def take_state(self, state: str) -> dict[str, Any] | None:
        """The login `state` stood for, exactly once: reading it deletes it (`GETDEL`)."""
        return self._open(await self._redis.getdel(f"slack:link:state:{state}"))

    async def hold_for_confirmation(self, record: dict[str, Any]) -> str:
        token = secrets.token_urlsafe(24)
        await self._redis.set(f"slack:link:confirm:{token}", self._seal(record), ex=_CONFIRM_SECONDS)
        return token

    async def take_confirmation(self, token: str) -> dict[str, Any] | None:
        return self._open(await self._redis.getdel(f"slack:link:confirm:{token}"))

    def _user_key(self, user_id: str) -> str:
        return f"slack:link:user:{tenant()}:{user_id}"

    def _account_key(self, sub: str) -> str:
        return f"slack:link:account:{tenant()}:{sub}"

    async def save(self, user_id: str, *, refresh_token: str, sub: str, account: str) -> None:
        await self._redis.set(self._user_key(user_id), self._seal({"refresh_token": refresh_token, "sub": sub, "account": account}))
        await self._redis.sadd(self._account_key(sub), user_id)

    async def load(self, user_id: str) -> dict[str, Any] | None:
        return self._open(await self._redis.get(self._user_key(user_id)))

    async def delete(self, user_id: str) -> bool:
        record = await self.load(user_id)
        if record is not None:
            await self._redis.srem(self._account_key(str(record.get("sub", ""))), user_id)
        return bool(await self._redis.delete(self._user_key(user_id)))

    async def users_for(self, sub: str) -> list[str]:
        """The Slack users who linked this account, for a pause a worker announced. Each is checked again when used: a stale entry only costs a refused refresh."""
        members = await self._redis.smembers(self._account_key(sub))
        return sorted(member if isinstance(member, str) else member.decode() for member in members)


class LinkedAuth:
    """`app.adapters.inbound.channels.door.Auth` for a Slack user who linked an account: a fresh access token from the stored refresh token."""

    def __init__(self, http: httpx.AsyncClient, store: LinkStore, user_id: str) -> None:
        self._http = http
        self._store = store
        self._user_id = user_id
        self._tokens: Tokens | None = None
        self._lock = asyncio.Lock()  # two clicks of one person must not refresh with the same token at once: a rotating server would revoke the link

    async def sign_in(self) -> str:
        """The account's id (the token's `sub`). Raises `SignInRefusedError("not_linked")` when there is no link, or the authorization server refused it."""
        async with self._lock:
            if self._tokens is None or not self._tokens.fresh():
                self._tokens = await self._refresh()
        return str(oauth.jwt_claims(self._tokens.access_token).get("sub", ""))

    async def _refresh(self) -> Tokens:
        record = await self._store.load(self._user_id)
        if record is None:
            raise SignInRefusedError("not_linked")
        try:
            tokens = await oauth.refresh_tokens(
                self._http,
                settings.web_auth_issuer.strip(),
                client_id=_client_id(),
                refresh_token=str(record["refresh_token"]),
                scope=settings.web_auth_scope.strip(),
                resource=settings.web_auth_audience.strip().rstrip("/"),
            )
        except SignInRefusedError as exc:
            if exc.reason == "credentials":  # refused, not unreachable: revoked, expired, or the person was disabled
                await self._store.delete(self._user_id)
                metrics.channel_slack_link_total.labels(step="refresh", outcome="revoked").inc()
                raise SignInRefusedError("not_linked") from exc
            metrics.channel_slack_link_total.labels(step="refresh", outcome="unavailable").inc()
            raise
        if tokens.refresh_token and tokens.refresh_token != record["refresh_token"]:
            await self._store.save(self._user_id, refresh_token=tokens.refresh_token, sub=str(record.get("sub", "")), account=str(record.get("account", "")))
        metrics.channel_slack_link_total.labels(step="refresh", outcome="ok").inc()
        return tokens

    async def headers(self) -> dict[str, str]:
        await self.sign_in()
        assert self._tokens is not None  # sign_in either set it or raised
        return {"Authorization": f"Bearer {self._tokens.access_token}"}

    async def reauthenticate(self) -> bool:
        self._tokens = None
        try:
            await self.sign_in()
        except SignInRefusedError:
            return False
        return True


@dataclass(frozen=True)
class ToConfirm:
    token: str
    slack: str
    account: str


class LinkFlow:
    def __init__(self, store: LinkStore, http: httpx.AsyncClient, api: SlackApi) -> None:
        self._store = store
        self._http = http
        self._api = api

    async def login(self, user_id: str, name: str) -> str:
        """The address of the authorization server's login page for this Slack user, to be shown to them alone."""
        state, challenge = await self._store.begin(user_id, name)
        metrics.channel_slack_link_total.labels(step="start", outcome="ok").inc()
        return oauth.authorize_url(
            settings.web_auth_issuer.strip(),
            client_id=_client_id(),
            redirect_uri=redirect_uri(),
            scope=settings.web_auth_scope.strip(),
            resource=settings.web_auth_audience.strip().rstrip("/"),
            state=state,
            challenge=challenge,
        )

    async def unlink(self, user_id: str) -> bool:
        removed = await self._store.delete(user_id)
        metrics.channel_slack_link_total.labels(step="unlink", outcome="ok").inc()
        return removed

    async def callback(self, code: str, state: str) -> ToConfirm | None:
        """The browser came back from the login page. Exchanges the code and returns what to ask the person, or None (refused: nothing is bound)."""
        record = await self._store.take_state(state)
        if record is None:
            metrics.channel_slack_link_total.labels(step="callback", outcome="refused").inc()
            return None
        try:
            tokens = await oauth.exchange_code(
                self._http,
                settings.web_auth_issuer.strip(),
                client_id=_client_id(),
                code=code,
                verifier=str(record["verifier"]),
                redirect_uri=redirect_uri(),
                resource=settings.web_auth_audience.strip().rstrip("/"),
            )
        except SignInRefusedError as exc:
            metrics.channel_slack_link_total.labels(step="callback", outcome="unavailable" if exc.reason == "unavailable" else "refused").inc()
            return None
        claims = oauth.jwt_claims(tokens.access_token)
        sub = str(claims.get("sub", ""))
        owner = claims.get("owner")
        if not sub or not tokens.refresh_token or (owner is not None and owner != tenant()):
            # No subject names nobody; no refresh token cannot be kept alive; another tenant's account is not this bot's to link.
            metrics.channel_slack_link_total.labels(step="callback", outcome="refused").inc()
            return None
        account = str(claims.get("displayName") or claims.get("name") or claims.get("preferred_username") or sub)  # displayName: the chat API's JWT-Custom token (it carries roles)
        token = await self._store.hold_for_confirmation({**record, "refresh_token": tokens.refresh_token, "sub": sub, "account": account})
        metrics.channel_slack_link_total.labels(step="callback", outcome="ok").inc()
        return ToConfirm(token, str(record["name"]), account)

    async def confirm(self, token: str) -> str | None:
        """The person pressed the button. Saves the link and tells them in Slack; returns the account name, or None (refused)."""
        record = await self._store.take_confirmation(token)
        if record is None:
            metrics.channel_slack_link_total.labels(step="confirm", outcome="refused").inc()
            return None
        await self._store.save(str(record["user_id"]), refresh_token=str(record["refresh_token"]), sub=str(record["sub"]), account=str(record["account"]))
        metrics.channel_slack_link_total.labels(step="confirm", outcome="ok").inc()
        await self._api.post(str(record["user_id"]), "Connected", [section(f"Connected to {record['account']}. Approvals that wait for you will come here; `/agent logout` disconnects.")])
        return str(record["account"])
