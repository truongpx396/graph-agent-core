"""A stand-in for Google's MCP servers: answers by tool name, in the shapes their own `tools/list` documents (read 2026-12-28), and keeps every request.
A tool that goes over REST instead reaches `rest`, the stand-in for the APIs."""
import json
from typing import Any

import httpx

from connected_apps.catalog import registry
from connected_apps.providers import MCP_RUNNERS, TOOL_RUNNERS

from .google import KEY, FakeGoogle
from .rows import with_a_row

ASKS = {"jsonrpc": "2.0", "id": 1, "result": {"resultType": "input_required", "requestState": "opaque", "inputRequests": {"approval_choice": {
    "method": "elicitation/create", "params": {"mode": "form", "message": "**Lunch** to bao@example.com", "requestedSchema": {}}}}}}


def result(content: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "result": {"resultType": "complete", "structuredContent": content, "content": [{"type": "text", "text": json.dumps(content)}]}}


def failed(status: str | None = None, reason: str = "", text: str = "secret provider words") -> dict:
    meta = {"_meta": {"google.com/error": {"status": status, "details": [{"reason": reason}]}}} if status else {}
    return {"jsonrpc": "2.0", "id": 1, "result": {"resultType": "complete", "isError": True, "content": [{"type": "text", "text": text}], **meta}}


class Server:
    """An answer is the tool's result as a dict, a whole JSON-RPC answer, an `httpx.Response` or an exception; a callable makes one from the arguments."""

    def __init__(self, **answers: Any) -> None:
        self.answers, self.requests, self.rest = dict(answers), [], FakeGoogle()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.url.host.endswith("mcp.googleapis.com"):
            return self.rest.handle(request)
        self.requests.append(request)
        params = json.loads(request.content)["params"]
        answer = self.answers[params["name"]]
        if callable(answer):
            answer = answer(params["arguments"])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer if "jsonrpc" in answer else result(answer))

    def calls(self) -> list[tuple[str, dict]]:
        return [(params["name"], params["arguments"]) for params in (json.loads(r.content)["params"] for r in self.requests)]

    def called(self, name: str) -> list[dict]:
        return [arguments for tool, arguments in self.calls() if tool == name]


async def run(server: Server, tool_id: str, **args) -> str:
    """Over MCP, or over REST where the app has no such tool there: what `runner.py` does with the setting on."""
    definition = registry.tool(tool_id)
    runners = TOOL_RUNNERS | {name: runner for tools in MCP_RUNNERS.values() for name, runner in tools.items()}
    return with_a_row(tool_id, await runners[tool_id]("access-token", definition.args.model_validate(args), httpx.MockTransport(server), 5.0, KEY))
