"""docs/INTEGRATION.md stays true: its adapter is run, as written, against the runtime and over every recording; its tables name every event, every error
kind and every recording; its links resolve."""
import json
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.adapters.inbound.api.main import app
from app.core.errors import ERROR_KINDS, ErrorCode
from tests.contract.runtime import DOMAIN, PRINCIPAL, Call, Runtime, Say
from tests.contract.test_recordings import RECORDINGS
from tests.openapi_conformance import REPO, load

GUIDE = (REPO / "docs" / "INTEGRATION.md").read_text(encoding="utf-8")
HEADERS = {**PRINCIPAL, "X-Domain": DOMAIN}
ANSWER = "There is nothing urgent in the queue today."


def _adapter() -> dict[str, Any]:
    (code,) = re.findall(r"<!-- adapter[^>]*-->\n```python\n(.*?)\n```", GUIDE, re.S)
    namespace: dict[str, Any] = {}
    exec(compile(code, "docs/INTEGRATION.md", "exec"), namespace)  # the repository's own documentation, run so it cannot drift
    return namespace


def _turn(message: str = "Anything urgent?") -> dict[str, str]:
    return {"thread_id": "thread-1", "message": message}


async def test_it_runs_a_turn_and_answers_its_approval(monkeypatch):
    adapter = _adapter()
    async with Runtime(monkeypatch) as rt:
        rt.model.script = [Call([("create_ticket", {"title": "VPN down"}, "call_1")]), Say("I opened ticket 5001.")]

        turn = await adapter["run"](rt.http, "/chat/stream/queued", _turn("Open a ticket: VPN down"), HEADERS)
        assert turn["outcome"] == "waiting" and turn["approval"]["items"][0]["title"] == "Create a support ticket"

        answer = {"thread_id": "thread-1", "approved": True, "approval_id": turn["approval"]["id"]}
        turn = await adapter["run"](rt.http, "/chat/resume", answer, HEADERS, turn)

    assert (turn["outcome"], turn["text"], turn["approval"]) == ("done", "I opened ticket 5001.", None)
    assert turn["tools"] == {"call_1": {"label": "Create a support ticket", "tier": "mutating", "outcome": "ok"}}
    assert turn["usage"]["model_calls"] == 2


class _Bytes(httpx.AsyncByteStream):
    def __init__(self, first: bytes) -> None:
        self.first = first

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.first
        raise httpx.ReadError("the connection was lost")


class _DropsOnce(httpx.AsyncBaseTransport):
    """Cuts the first response off after three frames and the position line of a fourth, whose data never arrives."""

    def __init__(self) -> None:
        self.inner = httpx.ASGITransport(app=app)
        self.requests: list[tuple[str, str | None]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.headers.get("Last-Event-ID")))
        response = await self.inner.handle_async_request(request)
        if len(self.requests) > 1:
            return response
        frames = (await response.aread()).decode().split("\n\n")
        cut = "\n\n".join(frames[:3]) + "\n\n" + frames[3].split("\n")[0] + "\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream", "x-request-id": response.headers["x-request-id"]}, stream=_Bytes(cut.encode()))


async def test_it_reads_on_after_a_dropped_connection_without_losing_or_repeating_a_word(monkeypatch):
    adapter = _adapter()
    async with Runtime(monkeypatch) as rt:
        rt.model.script = [Say(ANSWER)]
        transport = _DropsOnce()
        async with httpx.AsyncClient(transport=transport, base_url="http://runtime") as http:
            turn = await adapter["run"](http, "/chat/stream/queued", _turn(), HEADERS)

    assert (turn["outcome"], turn["text"]) == ("done", ANSWER)
    (first, again) = transport.requests
    assert first == ("POST", None) and again[0] == "GET" and again[1], "read on from the third frame, not sent again"


# After each of a recording's streams: the outcome the adapter reports. And the answer it holds at the end.
EXPECTED: dict[str, tuple[list[str | None], str]] = {
    "plain-answer": (["done"], ANSWER),
    "tool-call": (["done"], "Ticket 4821 is still open."),
    "parallel-tools": (["done"], "Both tickets are still open."),
    "approval-approved": (["waiting", "done"], "I opened ticket 5001 for the VPN."),
    "approval-declined": (["waiting", "done"], "I have not opened a ticket."),
    "stale-approval": (["waiting", "waiting", "lost", "done", "lost"], "I opened both tickets."),
    "message-while-paused": (["waiting", "blocked"], ""),
    "unattended-write": (["done"], "I could not open the ticket: it needs a person's approval."),
    "cancel-mid-stream": (["cancelled", "blocked"], "I will "),
    "cancel-while-paused": (["waiting", "cancelled"], ""),
    "answer-rewritten": (["done"], ANSWER),
    "dropped-connection": ([None, "done"], ANSWER),
    "worker-takeover": (["done"], ANSWER),
    "approval-worker-takeover": (["waiting", "done"], "I opened ticket 5001 for the VPN."),
    "connect-first": (["done"], "Connect Google Calendar first, then ask me again."),
    "worker-unreachable": (["lost", "done"], ANSWER),
    "budget-blocked": (["blocked"], ""),
}


@pytest.mark.parametrize("name", sorted(path.stem for path in RECORDINGS.glob("*.json")))
def test_its_fold_reads_every_recording(name):
    adapter = _adapter()
    turn, outcomes = adapter["new_turn"](), []
    for step in json.loads((RECORDINGS / f"{name}.json").read_text(encoding="utf-8"))["steps"]:
        if "frames" in step:
            for frame in step["frames"]:
                adapter["fold"](turn, frame["data"])
            outcomes.append(turn["outcome"])

    assert (outcomes, turn["text"] + turn["draft"]) == EXPECTED[name]


def test_the_events_table_names_every_event_the_contract_has():
    schema = load("openapi.json")["paths"]["/chat/stream/queued"]["post"]["responses"]["200"]["content"]["text/event-stream"]
    types = schema["itemSchema"]["properties"]["data"]["contentSchema"]["discriminator"]["mapping"]
    table = GUIDE.split("### Events")[1].split("## Approvals")[0]

    assert sorted(types) == sorted(re.findall(r"^\| `(\w+)` \|", table, re.M)[1:])  # the first row is the header


def test_every_error_code_the_table_names_has_the_kind_the_runtime_sends():
    table = GUIDE.split("## Errors")[1].split("## Usage")[0]
    named = 0
    for codes, kind in re.findall(r"^\| (`[\w`, ]+) \| `?(\w+)`? \|$", table, re.M):
        for code in re.findall(r"`(\w+)`", codes):
            sent = ERROR_KINDS.get(ErrorCode(code))
            assert (sent.value if sent else "none") == kind, code
            named += 1
    assert named >= 14


def test_it_lists_every_recording_and_every_link_resolves():
    assert sorted(set(re.findall(r"recordings/([\w-]+)\.json", GUIDE))) == sorted(path.stem for path in RECORDINGS.glob("*.json"))
    for target in re.findall(r"\]\(((?!https?:)[^)#]+)", GUIDE):
        assert (REPO / "docs" / target).exists(), target
