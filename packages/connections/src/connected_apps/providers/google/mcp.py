"""One call to a Google Workspace MCP server (specs/038 research.md R16, docs/TOOL_PATTERNS.md 216).

These are the transport, not the tools: the model is offered this package's own tools, with their cards and approvals, and never a server's list. The
servers keep no session, so a call is one POST with no `initialize` before it, and `mcp`'s client is not needed for that.

**Google may answer with a question for the person** (`input_required`) instead of doing the work. Its guide says the host must show it, so this never
answers one: nothing was done, and the tool says so. Saying in every request that we can take a question is what makes Google ask, not fail.
"""
import json
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel

from connected_apps.providers import oauth
from connected_apps.providers.api import NEVER_SENT
from connected_apps.providers.google.api import Google
from connected_apps.providers.types import OutcomeUnknownError, ToolRunner
from connected_apps.scrub import get_logger

logger = get_logger(__name__)

_VERSION = "2026-07-28"
_META = {
    "io.modelcontextprotocol/protocolVersion": _VERSION,
    "io.modelcontextprotocol/clientInfo": {"name": "Connected apps", "version": "1.0"},
    "io.modelcontextprotocol/clientCapabilities": {"elicitation": {"form": {}}},
}
_NEEDS_A_QUESTION = -32021
# JSON-RPC's "I did not understand this": the call never reached the tool.
_NEVER_RAN = frozenset({-32700, -32600, -32601, -32602})
# google.rpc codes that say no before doing anything. Any other (INTERNAL, UNAVAILABLE, none given) leaves a write's outcome unknown.
_REFUSED = {"INVALID_ARGUMENT": 400, "FAILED_PRECONDITION": 400, "OUT_OF_RANGE": 400, "UNAUTHENTICATED": 401, "PERMISSION_DENIED": 403, "NOT_FOUND": 404,
            "ALREADY_EXISTS": 409}

_MOST_BYTES = 20_000_000  # a document's structure is many times its text
_TOO_LONG = "this is too long to read here"
_ASKS = "Google wants the person to confirm this in a question of its own, and this app cannot show that question yet. They can do it in {app} themselves"
_BLOCKED = "the administrator of this Google account does not let AI agents do this in {app}"
_NOT_ENABLED = "{app}'s connection for AI agents is not switched on for this deployment. Its operator has to enable it"


class NotDoneError(Exception):
    """Google did not do it, for a reason the person can act on. `why` is this package's words, never Google's."""

    def __init__(self, why: str) -> None:
        self.why = why
        super().__init__(why)


def _message(content_type: str, text: str) -> Any:
    """The JSON-RPC answer, which comes as JSON or as an event stream that holds it."""
    if "text/event-stream" not in content_type:
        return json.loads(text)
    for event in text.replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].removeprefix(" ") for line in event.split("\n") if line.startswith("data:"))
        found = json.loads(data) if data else None
        if isinstance(found, dict) and ("result" in found or "error" in found):  # anything else is a notification on the way
            return found
    raise ValueError("no answer in the stream")


def _said(result: Mapping[str, Any]) -> str:
    """The text of a result. Only compared, or read as the JSON it should be: never repeated in an error."""
    return "\n".join(str(part.get("text") or "") for part in result.get("content") or [] if isinstance(part, Mapping))


def _code(value: object) -> str:
    """An error's code for the log. Google's own words are never written there, so what is not shaped like a code is left out."""
    return str(value) if re.fullmatch(r"-?[A-Za-z0-9_]{1,60}", str(value)) else "none given"


def _error_code(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        return _code(error.get("status") or error.get("code"))
    except (ValueError, KeyError, TypeError, AttributeError):
        return "none given"


class Mcp(Google):
    headers: ClassVar[dict[str, str]] = {"Accept": "application/json, text/event-stream", "Accept-Language": "en", "MCP-Protocol-Version": _VERSION}

    async def look(self, name: str, **arguments: Any) -> dict[str, Any]:
        """A tool that changes nothing. However it fails, nothing was done."""
        try:
            answer = await self._post(name, arguments, write=False)
        except httpx.HTTPError:
            answer = None
        if not isinstance(answer, dict):
            raise oauth.ProviderError(self.provider, "unavailable")
        return self._result(answer, write=False)

    async def change(self, name: str, **arguments: Any) -> dict[str, Any]:
        try:
            answer = await self._post(name, arguments, write=True)
        except NEVER_SENT:
            raise oauth.ProviderError(self.provider, "unavailable") from None
        if not isinstance(answer, dict):
            raise OutcomeUnknownError(f"{self.provider}: the answer to a write could not be read")
        return self._result(answer, write=True)

    async def _post(self, name: str, arguments: Mapping[str, Any], *, write: bool) -> Any:
        """The JSON-RPC answer, None when there is no reading it. A read can answer with a whole document, so one that is too long is not read to its end."""
        # The protocol wants the method and the tool's name in the headers too, equal to the body's: without them the answer is 400, "Header mismatch".
        headers = {"Mcp-Method": "tools/call", "Mcp-Name": name}
        kept = bytearray()
        async with self._client() as client, client.stream("POST", self.base, json=self._request(name, arguments), headers=headers) as response:
            if response.status_code >= 400:
                await response.aread()
                logger.warning("%s refused %s: HTTP %s, code %s", self.base, name, response.status_code, _error_code(response))
            self._check(response, write=write)
            async for chunk in response.aiter_bytes():
                kept += chunk
                if len(kept) > _MOST_BYTES and not write:
                    raise NotDoneError(_TOO_LONG)
        try:
            return _message(response.headers.get("content-type", ""), kept.decode("utf-8", errors="replace"))
        except ValueError:
            return None

    @staticmethod
    def _request(name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        given = {key: value for key, value in arguments.items() if value is not None}
        return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": given, "_meta": _META}}

    def _check(self, response: httpx.Response, *, write: bool) -> None:
        # A project that never enabled the server gets 403 with the server's whole tool list as the body.
        if response.status_code == 403 and '"tools"' in response.text:
            logger.warning("a Google MCP server is not enabled in the OAuth client's Google Cloud project: %s", self.base)
            raise NotDoneError(_NOT_ENABLED)
        if response.status_code == 401:
            # Google says "invalid token" for a client that is not marked as an agent's too, and reconnecting does not mend that.
            logger.warning("%s refused a token. If it refuses every account, the OAuth client lacks 'Use this client for an AI-powered agent'", self.base)
        super()._check(response, write=write)

    def _result(self, answer: Mapping[str, Any], *, write: bool) -> dict[str, Any]:
        error, result = answer.get("error"), answer.get("result")
        if isinstance(error, Mapping):
            logger.warning("%s refused a call: code %s", self.base, _code(error.get("code")))
            if error.get("code") == _NEEDS_A_QUESTION:
                raise NotDoneError(_ASKS)
            raise self._failed(400 if error.get("code") in _NEVER_RAN else None, write=write)
        if not isinstance(result, Mapping):
            raise self._failed(None, write=write)
        if result.get("resultType") == "input_required":
            raise NotDoneError(_ASKS)
        if result.get("isError"):
            raise self._tool_error(result, write=write)
        content = result.get("structuredContent")
        if content is None:
            try:
                content = json.loads(_said(result) or "{}")
            except ValueError:
                content = None
        if not isinstance(content, dict):
            raise self._failed(None, write=write)
        return content

    def _tool_error(self, result: Mapping[str, Any], *, write: bool) -> Exception:
        detail = (result.get("_meta") or {}).get("google.com/error") or {}  # not sent by every server, so the text is the fallback
        reasons = {str(one.get("reason")) for one in detail.get("details") or [] if isinstance(one, Mapping)}
        logger.warning("%s: a tool failed: %s, %s", self.base, _code(detail.get("status")), ", ".join(sorted(_code(one) for one in reasons)) or "no reason given")
        if "AdminPolicyBlock" in reasons or "administrator has blocked" in _said(result):
            return NotDoneError(_BLOCKED)
        if detail.get("status") == "RESOURCE_EXHAUSTED":
            return oauth.ProviderError(self.provider, "unavailable", 429)
        return self._failed(_REFUSED.get(str(detail.get("status"))), write=write)

    def _failed(self, status: int | None, *, write: bool) -> Exception:
        """`status` is the HTTP status a refusal means, None when Google did not say that nothing was done."""
        if status is not None:
            return oauth.ProviderError(self.provider, "refused", status)
        if write:
            return OutcomeUnknownError(f"{self.provider}: a write failed without saying whether it was done")
        return oauth.ProviderError(self.provider, "refused")


async def over_rest(mcp: Mcp, run: ToolRunner, args: BaseModel, key: uuid.UUID) -> str:
    """The same call over the REST API, for what Google always asks about. Decided before the server is asked, never after it said no: going around a
    question that was put would be answering it."""
    return await run(mcp.credential, args, mcp.transport, mcp.timeout, key)


def runner(app: str, server: str, work: Callable[[Mcp, Any, uuid.UUID], Awaitable[str]]) -> ToolRunner:
    """`work` as a tool's runner, over the MCP server at `server`. `app` is the name a person knows it by."""
    async def run(credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
        try:
            return await work(Mcp(server, credential, transport, timeout), args, key)
        except NotDoneError as refused:
            return f"Nothing was done: {refused.why.format(app=app)}."

    return run
