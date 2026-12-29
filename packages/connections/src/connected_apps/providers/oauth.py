"""OAuth 2.0 with each provider: the authorize URL (with PKCE), the code exchange, refresh and revoke (specs/038 research.md R5, R13).

One config per provider. The endpoints below are each provider's documented ones as of this writing and carry the day they
were read. What a run against the real provider showed is in quickstart.md section 4.

Every call goes through the host's transport (tests pass a fake), has `CONNECTED_APPS_TIMEOUT_SECONDS`, and on failure raises
`ProviderError` with a status class and nothing of the response: a provider's error body can echo the code or token it refused.
"""
import base64
import hashlib
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal
from urllib.parse import quote, urlencode

import httpx

from connected_apps.settings import Provider

Failure = Literal["unavailable", "refused"]


class ProviderError(Exception):
    """A provider call failed. `failure` is `unavailable` (no answer, a timeout, a 5xx: try later) or `refused` (a 4xx: it said no)."""

    def __init__(self, provider: str, failure: Failure, status: int | None = None) -> None:
        self.provider, self.failure, self.status = provider, failure, status
        super().__init__(f"{provider} {'did not answer' if failure == 'unavailable' else 'refused the request'}" + (f" (HTTP {status})" if status else ""))


@dataclass(frozen=True)
class ProviderConfig:
    authorize_url: str
    token_url: str
    revoke_url: str | None
    scope_separator: str = " "
    # How the client authenticates at the token endpoint: in the form body, or as HTTP Basic (Notion, X).
    client_auth: Literal["body", "basic"] = "body"
    pkce: bool = True
    # Withdrawing one token withdraws everything the person granted this client, so every app of this provider loses the account at once.
    revokes_everything: bool = False
    # The authorize parameter that says which account a reconnect is for, when the provider has one: it is given the account's id up to a `/`.
    account_hint: str | None = None
    extra_authorize_params: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    json_body: bool = False  # the token and revoke endpoints take JSON, not a form
    headers: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    # The provider does not say when an access token expires: one with no expiry is used until it is refused, not refreshed at every call.
    lasting_tokens: bool = False
    # Which token its revoke endpoint takes. "app": the client's own, with the account in the URL (Facebook), so no token of the person's is kept for it.
    revokes: Literal["refresh", "access", "app"] = "refresh"
    renews: bool = True  # False: it has no refresh, so a refused token needs the person again
    # The grant that trades the token of a sign-in for a long-lived one, at the same endpoint.
    extending_grant: str | None = None


# Every call to Notion names the version it was written against. Not the newest (2026-12-01): that one answers a database query with titles only.
NOTION_VERSION = "2026-03-11"

GRAPH_VERSION = "v27.0"  # Facebook's Graph API

# What Slack calls a token that opens nothing any more, in an answer with HTTP 200.
SLACK_TOKEN_GONE = frozenset({"invalid_auth", "token_revoked", "token_expired", "account_inactive", "not_authed"})

PROVIDERS: Mapping[Provider, ProviderConfig] = MappingProxyType({
    # Read 2026-12-27 (developers.google.com/identity/protocols/oauth2/web-server): offline access and a consent prompt are what make Google return a
    # refresh token every time. No `include_granted_scopes`: it would give the Calendar connection's token whatever Gmail was granted before it.
    "google": ProviderConfig(
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        revoke_url="https://oauth2.googleapis.com/revoke",
        revokes_everything=True,
        account_hint="login_hint",
        extra_authorize_params=MappingProxyType({"access_type": "offline", "prompt": "consent"}),
    ),
    # Read 2026-12-27 (developers.notion.com/docs/authorization, /reference/revoke-token). No scopes: what a connection may do is set in Notion's developer portal.
    "notion": ProviderConfig(
        authorize_url="https://api.notion.com/v1/oauth/authorize",
        token_url="https://api.notion.com/v1/oauth/token",
        revoke_url="https://api.notion.com/v1/oauth/revoke",
        client_auth="basic",
        pkce=False,
        extra_authorize_params=MappingProxyType({"owner": "user"}),
        json_body=True,
        headers=MappingProxyType({"Notion-Version": NOTION_VERSION}),
        lasting_tokens=True,
        revokes="access",
    ),
    # Read 2026-12-27 (docs.slack.dev/authentication/installing-with-oauth, /using-token-rotation, /using-pkce). Scopes are separated by commas, and a
    # person's go in `user_scope`. No PKCE: turning it on makes the Slack app a public client for good. A token lasts for ever unless the app turned rotation on.
    "slack": ProviderConfig(
        authorize_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",
        revoke_url="https://slack.com/api/auth.revoke",
        scope_separator=",",
        pkce=False,
        account_hint="team",
        lasting_tokens=True,
        revokes="access",
    ),
    "x": ProviderConfig(  # read 2026-12-28; a code is good for 30 seconds
        authorize_url="https://x.com/i/oauth2/authorize",
        token_url="https://api.x.com/2/oauth2/token",
        revoke_url="https://api.x.com/2/oauth2/revoke",
        client_auth="basic",
    ),
    # Read 2026-12-28 (developers.facebook.com/documentation/facebook-login/guides/advanced/manual-flow, /docs/facebook-login/guides/access-tokens/get-long-lived,
    # /docs/graph-api/reference/v27.0/user/permissions). A Page's token taken with a long-lived sign-in has no end; one taken with a short one stops within hours.
    # `rerequest`: without it Facebook does not ask again for what the person once declined, and a reconnect could never repair it.
    "facebook": ProviderConfig(
        authorize_url=f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth",
        token_url=f"https://graph.facebook.com/{GRAPH_VERSION}/oauth/access_token",
        revoke_url=f"https://graph.facebook.com/{GRAPH_VERSION}/{{account}}/permissions",
        scope_separator=",",
        pkce=False,
        revokes_everything=True,
        extra_authorize_params=MappingProxyType({"auth_type": "rerequest"}),
        lasting_tokens=True,
        revokes="app",
        renews=False,
        extending_grant="fb_exchange_token",
    ),
})


def _auth(config: ProviderConfig, client_id: str, client_secret: str) -> httpx.BasicAuth | None:
    """HTTP Basic for a provider that wants it; none for one that takes the client in the form body (added by the caller)."""
    return httpx.BasicAuth(client_id, client_secret) if config.client_auth == "basic" else None


def _body(config: ProviderConfig, fields: dict[str, str]) -> dict[str, Any]:
    return {"json": fields} if config.json_body else {"data": fields}


def new_verifier() -> str:
    return secrets.token_urlsafe(64)


def challenge(verifier: str) -> str:
    """RFC 7636 S256: base64url(sha256(verifier)) without padding."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def authorize_url(
    provider: Provider, *, client_id: str, redirect_uri: str, scopes: tuple[str, ...], state: str, verifier: str,
    extra: Mapping[str, str] = MappingProxyType({}), user_scopes: bool = False,
) -> str:
    config = PROVIDERS[provider]
    params: dict[str, str] = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "state": state}
    if scopes:
        params["user_scope" if user_scopes else "scope"] = config.scope_separator.join(scopes)
    if config.pkce:
        params |= {"code_challenge": challenge(verifier), "code_challenge_method": "S256"}
    params |= dict(config.extra_authorize_params) | dict(extra)
    return f"{config.authorize_url}?{urlencode(params)}"


async def _post_token(provider: Provider, form: dict[str, str], client_id: str, client_secret: str,
                      transport: httpx.AsyncBaseTransport | None, timeout: float) -> dict[str, Any]:
    config = PROVIDERS[provider]
    auth = _auth(config, client_id, client_secret)
    if config.client_auth == "body":
        form = form | {"client_id": client_id, "client_secret": client_secret}
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout, auth=auth) as client:
            response = await client.post(config.token_url, **_body(config, form), headers={"Accept": "application/json", **config.headers})
    except httpx.HTTPError:
        raise ProviderError(provider, "unavailable") from None
    if response.status_code >= 500:
        raise ProviderError(provider, "unavailable", response.status_code)
    try:
        body = response.json()
    except ValueError:
        raise ProviderError(provider, "unavailable", response.status_code) from None
    # Slack answers 200 with `"ok": false` when it refuses.
    if response.status_code >= 400 or not isinstance(body, dict) or body.get("ok") is False or "error" in body:
        raise ProviderError(provider, "refused", response.status_code)
    return body


async def exchange_code(provider: Provider, *, code: str, redirect_uri: str, verifier: str, client_id: str, client_secret: str,
                        transport: httpx.AsyncBaseTransport | None, timeout: float) -> dict[str, Any]:
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
    if PROVIDERS[provider].pkce:
        form["code_verifier"] = verifier
    tokens = await _post_token(provider, form, client_id, client_secret, transport, timeout)
    if grant := PROVIDERS[provider].extending_grant:
        tokens = await _post_token(provider, {"grant_type": grant, grant: str(tokens.get("access_token"))}, client_id, client_secret, transport, timeout)
    return tokens


async def refresh(provider: Provider, *, refresh_token: str, client_id: str, client_secret: str,
                  transport: httpx.AsyncBaseTransport | None, timeout: float) -> dict[str, Any]:
    if not PROVIDERS[provider].renews:
        raise ProviderError(provider, "refused")
    body = await _post_token(provider, {"grant_type": "refresh_token", "refresh_token": refresh_token}, client_id, client_secret, transport, timeout)
    # Slack gives a bot's new tokens at the top and, at the first exchange, a person's under `authed_user`. It does not say where a person's are here.
    person = body.get("authed_user")
    return person if "access_token" not in body and isinstance(person, dict) else body


async def revoke(provider: Provider, *, token: str, client_id: str, client_secret: str,
                 transport: httpx.AsyncBaseTransport | None, timeout: float, account: str = "") -> bool | None:
    """True when the provider confirmed, False when it failed, None when it has no revoke endpoint (the caller says what the person must do).
    `account` is the provider's id of who signed in, for one that withdraws by account and not by token."""
    config = PROVIDERS[provider]
    if config.revoke_url is None:
        return None
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout, auth=_auth(config, client_id, client_secret)) as client:
            if config.revokes == "app":
                response = await client.delete(config.revoke_url.format(account=quote(account, safe="")), headers={"Authorization": f"Bearer {client_id}|{client_secret}"})
            else:
                response = await client.post(config.revoke_url, **_body(config, {"token": token}), headers=dict(config.headers))
    except httpx.HTTPError:
        return False
    try:
        body = response.json()
    except ValueError:
        body = None
    if config.revokes == "app":
        return response.status_code < 400 and isinstance(body, dict) and body.get("success") is True
    if response.status_code < 400:
        # Slack refuses with a 200 too, and "withdrawn" must not be said of access that is still open.
        return not (isinstance(body, dict) and body.get("ok") is False) or body.get("error") in SLACK_TOKEN_GONE - {"token_expired"}
    # A token the provider no longer knows opens nothing, which is what was asked (RFC 7009 2.2 answers it with a 200): the person took the access
    # back there first, and telling them it "may still be listed" would send them to look for nothing.
    return isinstance(body, dict) and body.get("error") == "invalid_token"
