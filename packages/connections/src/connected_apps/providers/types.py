"""What a provider's modules are written against: the account a connect found, the shape of a tool's runner, and an outcome nobody knows."""
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from pydantic import BaseModel

from connected_apps.providers.oauth import ProviderError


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


class SourceError(Exception):
    """The app a tool reads its files from failed, not the one it writes to. Raised before the write, so nothing was done."""

    def __init__(self, cause: ProviderError) -> None:
        self.cause = cause
        super().__init__(str(cause))


class OutcomeUnknownError(TimeoutError):
    """A write was sent and its answer never came (a timeout, a broken connection, a 5xx): it may have run. A `TimeoutError`, because that is what a
    host already treats as "check before trying again"; any other error reads as "it failed", and a second attempt would send the email twice."""


# (token response, transport, timeout) -> the account, or each one the sign-in gave (a person's Facebook Pages), of which the person picks one
Identify = Callable[[Mapping[str, Any], httpx.AsyncBaseTransport | None, float], Awaitable[AccountInfo | tuple[AccountInfo, ...]]]
# (secret, transport, timeout) -> the account; raises SecretRefusedError
CheckSecret = Callable[[str, httpx.AsyncBaseTransport | None, float], Awaitable[AccountInfo]]
# (credential, args, transport, timeout, key) -> the provider's answer as text. Raises oauth.ProviderError when the provider answered with a
# failure. `key` is the same for every delivery of one tool call and different for any other: what a write marks its target with (research.md R8).
ToolRunner = Callable[[str, BaseModel, httpx.AsyncBaseTransport | None, float, uuid.UUID], Awaitable[str]]
# As `ToolRunner`, with the credential of the app it reads from (`ToolDefinition.source`) first. What it says went wrong there is a `SourceError`.
CarryingRunner = Callable[[str, str, BaseModel, httpx.AsyncBaseTransport | None, float, uuid.UUID], Awaitable[str]]
