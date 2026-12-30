"""One call to a provider's API, and what each way it can fail means.

The difference that matters is between a write that never left and one whose answer was lost. The first is `ProviderError` ("nothing was done"); the
second is `OutcomeUnknownError`, or the httpx error the runner turns into it. Nothing here retries.
"""
import json as jsonlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass, replace
from typing import Any, ClassVar, Literal, Self, TypeVar

import httpx
from pydantic import BaseModel

from connected_apps.providers import oauth
from connected_apps.providers.types import OutcomeUnknownError, ToolRunner
from connected_apps.settings import Provider

NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


@dataclass(frozen=True)
class Api:
    """A provider subclasses it with its name, and with what differs: a header every call needs, or its own way to say "slow down"."""

    base: str
    credential: str
    transport: httpx.AsyncBaseTransport | None
    timeout: float
    shared: httpx.AsyncClient | None = None  # one connection for many calls (`connected`); None: each call opens its own
    provider: ClassVar[Provider | Literal["telegram"]]  # Telegram has no OAuth, so it is no `Provider`
    headers: ClassVar[dict[str, str]] = {}

    @staticmethod
    def busy(response: httpx.Response) -> bool:
        return response.status_code == 429

    def answered(self, body: Mapping[str, Any], *, write: bool) -> None:
        """For a provider that refuses with HTTP 200: raises what the body says."""

    async def read(self, path: str, *, params: Any = None, json: Any = None) -> dict[str, Any]:
        """A call that changes nothing (a query can be a POST). However it fails, nothing was done."""
        try:
            return await self._call("POST" if json is not None else "GET", path, params, json, write=False)
        except httpx.HTTPError:
            raise oauth.ProviderError(self.provider, "unavailable") from None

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
            raise oauth.ProviderError(self.provider, "unavailable") from None
        return bytes(kept), False

    @asynccontextmanager
    async def connected(self) -> AsyncIterator[Self]:
        """The same API over one connection: a new one for each of many small calls takes longer than the calls."""
        async with self._new_client() as client:
            yield replace(self, shared=client)

    @asynccontextmanager
    async def stream(self, path: str, *, params: Any = None) -> AsyncIterator[AsyncIterator[bytes]]:
        """The body as it comes, for a file that is passed on and never held whole. Only its own failures become a `ProviderError`: what the caller does
        with the bytes in between can fail too, and that is not this provider's."""
        async with self._client() as client:
            try:
                response = await client.send(client.build_request("GET", self.base + path, params=params), stream=True)
            except httpx.HTTPError:
                raise oauth.ProviderError(self.provider, "unavailable") from None
            try:
                if response.status_code >= 400:
                    await response.aread()
                self._check(response, write=False)
                yield self._pieces(response)
            finally:
                await response.aclose()

    async def _pieces(self, response: httpx.Response) -> AsyncIterator[bytes]:
        try:
            async for piece in response.aiter_bytes():
                yield piece
        except httpx.HTTPError:
            raise oauth.ProviderError(self.provider, "unavailable") from None

    async def read_large(self, path: str, *, params: Any = None, at_most: int) -> dict[str, Any] | None:
        """As `read`, for an answer as long as someone's document: None when it is longer than `at_most` bytes."""
        content, cut = await self.download(path, params=params, at_most=at_most)
        if cut:
            return None
        try:
            return dict(jsonlib.loads(content))
        except (ValueError, TypeError):
            raise oauth.ProviderError(self.provider, "unavailable") from None

    async def write(self, method: Literal["POST", "PUT", "PATCH", "DELETE"], path: str, *, params: Any = None, json: Any = None,
                    content: bytes | None = None, content_type: str | None = None) -> dict[str, Any]:
        """`content` with its `content_type` is a body that is not JSON (a file's upload)."""
        try:
            return await self._call(method, path, params, json, content, content_type, write=True)
        except NEVER_SENT:
            raise oauth.ProviderError(self.provider, "unavailable") from None

    def _client(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        return nullcontext(self.shared) if self.shared else self._new_client()

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, timeout=self.timeout, headers={"Authorization": f"Bearer {self.credential}", **self.headers})

    def _check(self, response: httpx.Response, *, write: bool) -> None:
        status = response.status_code
        if status >= 500:
            if write:
                raise OutcomeUnknownError(f"{self.provider} answered HTTP {status} to a write")
            raise oauth.ProviderError(self.provider, "unavailable", status)
        if self.busy(response):
            raise oauth.ProviderError(self.provider, "unavailable", status)
        if status >= 400:
            raise oauth.ProviderError(self.provider, "refused", status)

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
                raise OutcomeUnknownError(f"{self.provider}: the answer to a write could not be read")
            raise oauth.ProviderError(self.provider, "unavailable", response.status_code)
        self.answered(body, write=write)
        return body


_Api = TypeVar("_Api", bound=Api)


def runner(api: type[_Api], base: str, work: Callable[[_Api, Any, uuid.UUID], Awaitable[str]]) -> ToolRunner:
    """`work` as a tool's runner, over the provider's API at `base`."""
    async def run(credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
        return await work(api(base, credential, transport, timeout), args, key)

    return run


def same_words(given: str, found: str) -> bool:
    """A title or subject as the model repeats it, against the real one: spacing and case aside. An approval card shows the given one, so a write that acts
    on an id checks that the two are the same thing before it runs."""
    return " ".join(given.split()).casefold() == " ".join(found.split()).casefold()


def another(kind: str, given: str, found: str) -> str:
    """What a write answers when the id is not the thing the card named."""
    return f"Nothing was done: the {kind} with that id is {found or '(no name)'!r}, not {given!r}. Look it up again and use the id beside the right one."
