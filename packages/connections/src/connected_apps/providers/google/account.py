"""Who connected: the token response's `id_token` says it, so no second call is made."""
import base64
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from connected_apps.providers import oauth
from connected_apps.providers.types import AccountInfo


def _claims(id_token: object) -> dict[str, Any]:
    """The payload of the id token. Its signature is not checked, which Google allows for a token that came straight from its token endpoint over
    HTTPS (developers.google.com/identity/openid-connect/openid-connect, read 2026-12-27). Never use this on one that came any other way."""
    try:
        payload = str(id_token).split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}


async def identify(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    claims = _claims(tokens.get("id_token"))
    subject, refresh_token, access_token = claims.get("sub"), tokens.get("refresh_token"), tokens.get("access_token")
    # Without a refresh token the connection would die within the hour, and without a `sub` nobody knows whose it is: neither is stored.
    if not (subject and refresh_token and access_token):
        raise oauth.ProviderError("google", "refused")
    expires_in = tokens.get("expires_in")
    return AccountInfo(
        provider_account_id=str(subject), display_name=str(claims.get("email") or subject),
        # What the person allowed, which can be less than what was asked: Google's page lets them untick a scope.
        granted_scopes=tuple(str(tokens.get("scope") or "").split()),
        secret=str(refresh_token), access_token=str(access_token),
        access_expires_at=datetime.now(UTC) + timedelta(seconds=int(expires_in)) if isinstance(expires_in, int | float) else None,
    )
