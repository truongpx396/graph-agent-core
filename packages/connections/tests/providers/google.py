"""A stand-in for Google's APIs: answers by method and path, in the shapes Google's reference documents, and keeps every request."""
import base64
import json
import uuid
from collections.abc import Callable
from email import message_from_bytes, policy
from typing import Any
from urllib.parse import parse_qs

import httpx

from connected_apps.catalog import registry
from connected_apps.providers import TOOL_RUNNERS

from .rows import with_a_row

KEY = uuid.UUID("11111111-2222-5333-8444-555555555555")
Answer = dict | int | Exception | Callable[[httpx.Request], Any]


class FakeGoogle:
    def __init__(self) -> None:
        self.answers: dict[tuple[str, str], Answer] = {}
        self.requests: list[httpx.Request] = []

    def on(self, method: str, path: str, answer: Answer) -> None:
        """`path` is what follows the API's base; an int is a bare status."""
        self.answers[(method, path)] = answer

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.raw_path.decode().split("?")[0].removeprefix("/gmail/v1/users/me").removeprefix("/calendar/v3")
        answer = self.answers[(request.method, path)]
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": {"code": answer, "message": "secret provider words"}} if answer >= 400 else None)
        return httpx.Response(200, json=answer)

    def sent(self, method: str, path_end: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.endswith(path_end)]


async def run(google: FakeGoogle, tool_id: str, key: uuid.UUID = KEY, **args: Any) -> str:
    """The tool as the runner calls it: the arguments through the catalog's model."""
    definition = registry.tool(tool_id)
    assert definition is not None
    text = await TOOL_RUNNERS[tool_id]("access-token", definition.args.model_validate(args), httpx.MockTransport(google.handle), 5.0, key)
    return with_a_row(tool_id, text)


def body(request: httpx.Request) -> dict:
    return json.loads(request.content)


def query(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.url.query.decode())


def mail(resource: dict):
    """The email inside a Gmail message resource."""
    return message_from_bytes(base64.urlsafe_b64decode(resource["raw"]), policy=policy.default)


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")
