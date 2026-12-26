"""One call to a Google API, and what each way it can fail means.

The difference that matters is between a write that never left and one whose answer was lost. The first is `ProviderError` ("nothing was done"); the
second is `OutcomeUnknownError`, or the httpx error the runner turns into it. Nothing here retries.
"""
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from connected_apps.providers import oauth
from connected_apps.providers.types import OutcomeUnknownError

# 403s that mean "slow down", not "you may not".
_RATE_LIMITS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _reasons(response: httpx.Response) -> set[str]:
    """The error reasons Google names. Only compared with the list above: a body is never repeated to anyone."""
    try:
        errors = response.json()["error"]["errors"]
        return {str(error["reason"]) for error in errors}
    except (ValueError, KeyError, TypeError):
        return set()


@dataclass(frozen=True)
class Google:
    base: str
    credential: str
    transport: httpx.AsyncBaseTransport | None
    timeout: float

    async def read(self, path: str, *, params: Any = None, json: Any = None) -> dict[str, Any]:
        """A call that changes nothing (the free/busy query is a POST). However it fails, nothing was done."""
        try:
            return await self._call("POST" if json is not None else "GET", path, params, json, write=False)
        except httpx.HTTPError:
            raise oauth.ProviderError("google", "unavailable") from None

    async def write(self, method: Literal["POST", "PATCH", "DELETE"], path: str, *, params: Any = None, json: Any = None) -> dict[str, Any]:
        try:
            return await self._call(method, path, params, json, write=True)
        except _NEVER_SENT:
            raise oauth.ProviderError("google", "unavailable") from None

    async def _call(self, method: str, path: str, params: Any, json: Any, *, write: bool) -> dict[str, Any]:
        async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout, headers={"Authorization": f"Bearer {self.credential}"}) as client:
            response = await client.request(method, self.base + path, params=params, json=json)
        status = response.status_code
        if status >= 500:
            if write:
                raise OutcomeUnknownError(f"Google answered HTTP {status} to a write")
            raise oauth.ProviderError("google", "unavailable", status)
        if status == 429 or (status == 403 and _reasons(response) & _RATE_LIMITS):
            raise oauth.ProviderError("google", "unavailable", status)
        if status >= 400:
            raise oauth.ProviderError("google", "refused", status)
        if not response.content:  # a delete
            return {}
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            if write:
                raise OutcomeUnknownError("Google's answer to a write could not be read")
            raise oauth.ProviderError("google", "unavailable", status)
        return body


def same_words(given: str, found: str) -> bool:
    """A title or subject as the model repeats it, against the real one: spacing and case aside. An approval card shows the given one, so a write that acts
    on an id checks that the two are the same thing before it runs."""
    return " ".join(given.split()).casefold() == " ".join(found.split()).casefold()
