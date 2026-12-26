"""What each provider adds beyond OAuth itself: who the connected account is, and how a pasted secret is checked.

Registries by app id, empty until each provider's pull request fills its entries (PR 7 Google, PR 11 Notion, ...): an OAuth app registers an
`Identify` (the token response to the account's id, name and granted scopes), and a secret app registers a `CheckSecret`. A connect for an
app with no entry is refused as `provider_error`, never stored half-known.
"""
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx


@dataclass(frozen=True)
class AccountInfo:
    provider_account_id: str
    display_name: str  # an email, a workspace, `@bot`
    granted_scopes: tuple[str, ...]
    secret: str  # what is sealed and kept: the refresh token, a long-lived token or the pasted secret
    access_token: str | None = None  # a short-lived token to seal beside it, when the provider gave one
    access_expires_at: datetime | None = None


class SecretRefusedError(Exception):
    """The provider did not accept a pasted secret. The message is the app's own words, never the provider's body."""


# (token response, transport, timeout) -> the account
Identify = Callable[[Mapping[str, Any], httpx.AsyncBaseTransport | None, float], Awaitable[AccountInfo]]
# (secret, transport, timeout) -> the account; raises SecretRefusedError
CheckSecret = Callable[[str, httpx.AsyncBaseTransport | None, float], Awaitable[AccountInfo]]

IDENTIFY: dict[str, Identify] = {}  # by app id: Slack and the Slack bot share a provider but read different tokens
CHECK_SECRET: dict[str, CheckSecret] = {}  # by app id
