"""The runtime a platform talks to, whole and in one process: the real API routes, the real queue and worker and the real graph, over an in-memory Redis.
Only the model and two tools are scripted. `Runtime.send` returns what the client saw, and `Normaliser` fixes the values that differ on every run, so a
recording is the same on every machine and still valid against the OpenAPI document."""
import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from app.adapters.inbound.api.main import app
from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.workers import agent_worker
from app.adapters.inbound.workers.streams import claim_job, publish_result
from app.adapters.outbound.redis import queue
from app.agent.cost import pricing
from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import core as runtime_core
from app.agent.runtime import stream as stream_module
from app.agent.runtime.core import bind_domain
from app.core.config import CHAT_MODEL
from app.domains.shared.app_tools import connect_prompt
from app.ports.outbound import cost as cost_ports
from app.ports.outbound import models as model_ports
from app.ports.outbound.domains import AgentManifest, Effect, ToolDisplay
from app.ports.outbound.jobs import (
    requests_stream_key,
    results_stream_key,
    status_event,
)
from app.ports.outbound.sessions import session_store
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.agent.fakes import Domain
from tests.fakes.cost import InMemoryBudgetHoldStore, InMemoryUsageEventStore
from tests.fakes.sessions import InMemorySessionStore

DOMAIN = "support"
PRINCIPAL = {"X-Tenant-Id": "acme", "X-Principal-Id": "dana"}  # header mode; behind the front door a client sends a token instead
FIXED_TIME = "2026-01-01T00:00:00.000+00:00"
MODEL_NAME = "example/small-model"


# --- the scripted model and tools -------------------------------------------------------------------------------------------------------------------------


@dataclass
class Say:
    """An answer, streamed word by word. With `hold`, the model stops after the first word until the event is set."""

    text: str
    hold: asyncio.Event | None = None


@dataclass
class Call:
    """Tool calls: `(name, args, call id)` each."""

    calls: list[tuple[str, dict[str, Any], str]]


class ScriptedModel(BaseChatModel):
    script: list[Any]
    holding: Any = None  # set while an answer is held after its first word

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":
        return self

    @staticmethod
    def _usage() -> dict[str, int]:
        return {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> ChatResult:
        reply = self.script.pop(0)
        calls = [{"name": n, "args": a, "id": i} for n, a, i in reply.calls] if isinstance(reply, Call) else []
        message = AIMessage(content="" if calls else reply.text, tool_calls=calls, usage_metadata=self._usage())
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        reply = self.script.pop(0)
        if isinstance(reply, Call):
            chunks = [{"name": n, "args": json.dumps(a), "id": i, "index": k} for k, (n, a, i) in enumerate(reply.calls)]
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=chunks, usage_metadata=self._usage()))
            return
        words = re.findall(r"\S+\s*", reply.text)
        for position, word in enumerate(words):
            usage = self._usage() if position == len(words) - 1 else None
            yield ChatGenerationChunk(message=AIMessageChunk(content=word, usage_metadata=usage))
            if position == 0 and reply.hold is not None:
                self.holding.set()
                await reply.hold.wait()


@tool
async def lookup_ticket(ticket_id: int) -> str:
    """Look up one support ticket."""
    if ticket_id == 4821:
        await asyncio.sleep(0.05)  # so that of two parallel lookups the second ends first, and only `call_id` pairs them
    return f"Ticket #{ticket_id}: VPN down, status open."


@tool
async def create_ticket(title: str) -> str:
    """Open a support ticket."""
    return f'Created ticket #5001: "{title}".'


@tool
async def find_meeting(day: str) -> str:
    """Find a meeting in the person's calendar."""
    # What a connected-app tool answers when the person has not connected the app (specs/038 contracts/http-api.md).
    return json.dumps({"connected_apps_refusal": {"kind": "not_connected", "app": "googlecalendar", "app_name": "Google Calendar",
                                                  "message": "Google Calendar is not connected for you or your team."}})


DISPLAY = {
    "lookup_ticket": ToolDisplay(
        label="Look up a ticket",
        subject=lambda args: f"#{args['ticket_id']}",
        summarize=lambda result: "open" if "status open" in result else None,
    ),
    "create_ticket": ToolDisplay(
        label="Create a support ticket",
        describe=lambda args: Effect(f'Opens a ticket titled "{args["title"]}"', target="Support queue", visible_to="Support team"),
        subject=lambda args: f'"{args["title"]}"',
        summarize=lambda result: "Ticket #5001 created",
    ),
    "find_meeting": ToolDisplay(label="Find a meeting", connect=connect_prompt),
}


class _Domain(Domain):
    def tool_display(self) -> dict[str, ToolDisplay]:
        return DISPLAY


# --- the runtime ------------------------------------------------------------------------------------------------------------------------------------------


class _Redis(FakeRedis):
    """A real `XREAD ... BLOCK` waits; the base fake answers at once, so a reader of a quiet stream would never let the worker run."""

    async def xread(self, streams: dict, block: int | None = None, count: int | None = None) -> list:
        found = await super().xread(streams, block=block, count=count)
        if not found:
            await asyncio.sleep(0.002)
        return found


class _Sessions(InMemorySessionStore):
    """Keeps the title a conversation was first given, as the table does: it is what the approvals list shows."""

    async def claim(self, tenant: str, principal: str, thread_id: str, title: str, domain: str) -> bool:
        new = thread_id not in self.rows
        owned = await super().claim(tenant, principal, thread_id, title, domain)
        if new:
            self.rows[thread_id]["title"] = title
        return owned


class _Models:
    async def resolve(self, alias: str) -> str:
        return MODEL_NAME

    async def model_info(self) -> list:
        return []


async def _priced() -> list[dict[str, Any]]:
    return [{"model_name": CHAT_MODEL, "model_info": {"input_cost_per_token": 0.000001, "output_cost_per_token": 0.000002}}]


async def _no_cache(*args: Any, **kwargs: Any) -> None:
    return None


class Runtime:
    def __init__(self, monkeypatch: Any) -> None:
        self.monkeypatch = monkeypatch
        self.model = ScriptedModel(script=[])
        self.redis = _Redis()
        self.sessions = _Sessions()
        self.spend = InMemoryUsageEventStore()
        self.worker_running = True
        manifest = AgentManifest(name="support", system_prompt="You run a support desk.", prefetch="never", suggest_followups=False)
        domain = _Domain([lookup_ticket, create_ticket, find_meeting], {"lookup_ticket": "read_only", "create_ticket": "mutating", "find_meeting": "read_only"})
        self.graph = build_graph(manifest, domain, GraphDeps(llm=self.model, cache_get=_no_cache, cache_set=_no_cache), MemorySaver())

        async def this_graph(*args: Any, **kwargs: Any) -> Any:
            return self.graph

        monkeypatch.setattr(runtime_core, "init_graph_async", this_graph)
        monkeypatch.setattr(queue, "get_client", lambda: self.redis)
        monkeypatch.setattr(pricing, "_fetch_model_info", _priced)
        monkeypatch.setattr(stream_module, "_CANCEL_POLL_INTERVAL_SECONDS", 0.0)  # a stop is seen at the very next event, not within 250 ms
        for limit in ("MAX_COST_USD_PER_TENANT_PER_DAY", "MAX_COST_USD_PER_TENANT_PER_MONTH", "MAX_COST_USD_PER_PRINCIPAL_PER_DAY", "MAX_COST_USD_PER_PRINCIPAL_PER_MONTH"):
            monkeypatch.setattr(runtime_core, limit, 1000.0)  # whatever this machine's .env says

    async def __aenter__(self) -> "Runtime":
        self._ports = [
            session_store.overriding(self.sessions),
            cost_ports.usage_events.overriding(self.spend),
            cost_ports.budget_holds.overriding(InMemoryBudgetHoldStore()),
            model_ports.model_catalog.overriding(_Models()),
        ]
        for port in self._ports:
            port.__enter__()
        self.model.holding = asyncio.Event()
        self._jobs: set[asyncio.Task] = set()
        self._worker = asyncio.create_task(self._work())
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://runtime")
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._worker.cancel()
        for job in self._jobs:
            job.cancel()
        await asyncio.gather(self._worker, *self._jobs, return_exceptions=True)
        await self.http.aclose()
        for port in reversed(self._ports):
            port.__exit__(None, None, None)

    async def _work(self) -> None:
        """One worker: each job on the stream is run as it arrives, several at once, as the real one does."""
        taken: set[str] = set()
        while True:
            if self.worker_running:
                for entry_id, fields in list(self.redis.streams.get(requests_stream_key(DOMAIN), [])):
                    if entry_id not in taken:
                        taken.add(entry_id)
                        self._jobs.add(asyncio.create_task(agent_worker.process_request(self.redis, entry_id, fields, domain=DOMAIN)))
            await asyncio.sleep(0.002)

    def no_worker(self) -> None:
        """No worker serves the domain, and the API gives up almost at once (30 s in a deployment). Set `worker_running` to bring one back."""
        self.worker_running = False
        self.monkeypatch.setitem(chat_router._queued_sse_response.__kwdefaults__, "first_event_deadline_seconds", 0.05)

    async def lose_the_worker_after(self, event_type: str) -> None:
        """The first worker takes the next job, sends events up to the first `event_type` and dies; the reclaim path, the real one, hands the job on."""
        self.worker_running = False
        stream = requests_stream_key(DOMAIN)
        while not self.redis.streams.get(stream):
            await asyncio.sleep(0.002)
        entry_id, fields = self.redis.streams[stream][0]
        job = json.loads(fields["payload"])
        request_id = job["request_id"]
        with bind_domain(DOMAIN):
            await claim_job(self.redis, request_id)
            await publish_result(self.redis, request_id, status_event("started", worker=agent_worker.WORKER_LABEL))
            if job["kind"] == "turn":
                run = stream_module.astream_events_turn(job["text"], job["thread_id"], job["ctx"])
            else:
                answered = await agent_worker._answered_pause(self.redis, request_id, job)
                run = stream_module.astream_events_resume(job["thread_id"], approved=job["approved"], ctx=job["ctx"], approval_id=answered)
            async with aclosing(run) as events:
                async for event in events:
                    await publish_result(self.redis, request_id, event)
                    if event["type"] == event_type:
                        break  # nothing after this: no end of turn, and the job is never acknowledged
        await agent_worker._handle_reclaimed_job(self.redis, entry_id, fields, graph=self.graph, domain=DOMAIN)
        self.worker_running = True

    def events_published(self, request_id: str) -> list[dict[str, Any]]:
        return [json.loads(fields["payload"]) for _, fields in self.redis.streams.get(results_stream_key(request_id), [])]

    async def send(self, method: str, path: str, *, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> dict[str, Any]:
        """One request and everything the client got back: a streaming route's frames, or the JSON of any other."""
        sent = {"X-Domain": DOMAIN, **(headers or {})}
        response = await asyncio.wait_for(self.http.request(method, path, json=body, headers={**PRINCIPAL, **sent}), timeout=20)
        step: dict[str, Any] = {"request": {"method": method, "path": path, "headers": sent, **({"body": body} if body is not None else {})}, "status": response.status_code}
        if response.headers.get("content-type", "").startswith("text/event-stream"):
            step["response_headers"] = {"X-Request-Id": response.headers["x-request-id"]}
            step["frames"] = list(_frames(response.text))
        else:
            step["json"] = response.json()
        return step

    async def turn(self, message: str, **body: Any) -> dict[str, Any]:
        return await self.send("POST", "/chat/stream/queued", body={"thread_id": "thread-1", "message": message, **body})

    async def resume(self, approval_id: str, *, approved: bool) -> dict[str, Any]:
        return await self.send("POST", "/chat/resume", body={"thread_id": "thread-1", "approved": approved, "approval_id": approval_id})


def _frames(text: str) -> Any:
    """Server-sent events as a client reads them. A block with no `data` is a keepalive comment."""
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if line and not line.startswith(":"))
        if "data" in fields:
            yield {"id": fields["id"], "data": json.loads(fields["data"])}


def last_event(step: dict[str, Any]) -> dict[str, Any]:
    return step["frames"][-1]["data"]


# --- what differs on every run ----------------------------------------------------------------------------------------------------------------------------


class Normaliser:
    """Replaces what differs on every run with fixed values of the same shape, keeping which values are the SAME: an approval id still matches the answer
    that names it, and a `Last-Event-ID` still points at its frame."""

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.requests: dict[str, str] = {}
        self.positions: dict[str, str] = {}
        self.approvals: dict[str, str] = {}
        self.messages: dict[str, str] = {}  # numbered as they are met: an answer's id is the same on `done` and in the transcript
        for step in steps:
            if "response_headers" in step:
                self._number(self.requests, step["response_headers"]["X-Request-Id"], "request-{}")
            for frame in step.get("frames", []):
                self._number(self.positions, frame["id"], "{}-0")
                if "approval_id" in frame["data"]:
                    self._number(self.approvals, frame["data"]["approval_id"], "apr_{}")

    @staticmethod
    def _number(known: dict[str, str], value: str, shape: str) -> None:
        known.setdefault(value, shape.format(len(known) + 1))

    def __call__(self, value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {k: self(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self(item, key) for item in value]
        if key in ("at", "requested_at", "created_at", "last_active_at") and value:
            return FIXED_TIME
        if key == "worker":
            return "w-00000000"
        if key == "message_id" and value:
            self._number(self.messages, value, "message-{}")
            return self.messages[value]
        if key in ("duration_ms", "worked_ms"):  # real elapsed time: a step's, and a paused turn's `trail` over its steps
            return 5
        if key == "cost_usd" and value is not None:
            return round(value, 6)  # the sum of floats, without its last digits
        if isinstance(value, str):
            for known in (self.requests, self.approvals, self.positions):
                for real, fixed in known.items():
                    value = value.replace(real, fixed)
            return re.sub(r"after \d+s —", "after 30s —", value)
        return value
