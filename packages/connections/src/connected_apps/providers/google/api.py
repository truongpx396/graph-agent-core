"""One call to a Google API, and what each way it can fail means.

The difference that matters is between a write that never left and one whose answer was lost. The first is `ProviderError` ("nothing was done"); the
second is `OutcomeUnknownError`, or the httpx error the runner turns into it. Nothing here retries.
"""
import json as jsonlib
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from connected_apps.providers import oauth
from connected_apps.providers.types import OutcomeUnknownError, ToolRunner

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

    async def download(self, path: str, *, params: Any = None, at_most: int) -> tuple[bytes, bool]:
        """The body as it is, and whether it was longer than `at_most` bytes: the rest is never read, so a huge file does not fill the worker's memory."""
        kept = bytearray()
        try:
            async with self._client() as client, client.stream("GET", self.base + path, params=params) as response:
                if response.status_code >= 400:
                    await response.aread()
                self._check(response, write=False)
                async for chunk in response.aiter_bytes():
                    kept += chunk
                    if len(kept) > at_most:
                        return bytes(kept[:at_most]), True
        except httpx.HTTPError:
            raise oauth.ProviderError("google", "unavailable") from None
        return bytes(kept), False

    async def read_large(self, path: str, *, params: Any = None, at_most: int) -> dict[str, Any] | None:
        """As `read`, for an answer as long as someone's document: None when it is longer than `at_most` bytes."""
        content, cut = await self.download(path, params=params, at_most=at_most)
        if cut:
            return None
        try:
            return dict(jsonlib.loads(content))
        except (ValueError, TypeError):
            raise oauth.ProviderError("google", "unavailable") from None

    async def write(self, method: Literal["POST", "PUT", "PATCH", "DELETE"], path: str, *, params: Any = None, json: Any = None,
                    content: bytes | None = None, content_type: str | None = None) -> dict[str, Any]:
        """`content` with its `content_type` is a body that is not JSON (a file's upload)."""
        try:
            return await self._call(method, path, params, json, content, content_type, write=True)
        except _NEVER_SENT:
            raise oauth.ProviderError("google", "unavailable") from None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=self.timeout, headers={"Authorization": f"Bearer {self.credential}"})

    @staticmethod
    def _check(response: httpx.Response, *, write: bool) -> None:
        status = response.status_code
        if status >= 500:
            if write:
                raise OutcomeUnknownError(f"Google answered HTTP {status} to a write")
            raise oauth.ProviderError("google", "unavailable", status)
        if status == 429 or (status == 403 and _reasons(response) & _RATE_LIMITS):
            raise oauth.ProviderError("google", "unavailable", status)
        if status >= 400:
            raise oauth.ProviderError("google", "refused", status)

    async def _call(self, method: str, path: str, params: Any, json: Any, content: bytes | None = None, content_type: str | None = None, *,
                    write: bool) -> dict[str, Any]:
        async with self._client() as client:
            response = await client.request(method, self.base + path, params=params, json=json, content=content,
                                            headers={"Content-Type": content_type} if content_type else None)
        self._check(response, write=write)
        if not response.content:  # a delete
            return {}
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            if write:
                raise OutcomeUnknownError("Google's answer to a write could not be read")
            raise oauth.ProviderError("google", "unavailable", response.status_code)
        return body


def runner(base: str, work: Callable[[Google, Any, uuid.UUID], Awaitable[str]]) -> ToolRunner:
    """`work` as a tool's runner, over the API at `base`."""
    async def run(credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
        return await work(Google(base, credential, transport, timeout), args, key)

    return run


def same_words(given: str, found: str) -> bool:
    """A title or subject as the model repeats it, against the real one: spacing and case aside. An approval card shows the given one, so a write that acts
    on an id checks that the two are the same thing before it runs."""
    return " ".join(given.split()).casefold() == " ".join(found.split()).casefold()


def another(kind: str, given: str, found: str) -> str:
    """What a write answers when the id is not the thing the card named."""
    return f"Nothing was done: the {kind} with that id is {found or '(no name)'!r}, not {given!r}. Look it up again and use the id beside the right one."
