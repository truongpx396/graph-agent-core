"""A worker dies while it carries out an approval answer (GRAPH_PATTERNS.md pattern 119). Answering again found nothing waiting (`checkpoint_lost`) although
the approved call had run, and the turn was never finished. Against a real graph and its checkpoints, through the reclaim path."""
import json
from contextlib import aclosing
from typing import Annotated

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import InjectedToolCallId, tool

from app.adapters.inbound.workers import agent_worker
from app.agent.graph.build import GraphDeps
from app.agent.runtime import stream as stream_module
from app.ports.outbound.domains import AgentManifest
from app.ports.outbound.jobs import requests_stream_key, results_stream_key
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.agent.fakes import Domain, queue_llm
from tests.conftest import TEST_CTX
from tests.ecorp import build_graph

THREAD = "t-answer"
ANSWER = "I saved the note you asked me for."
STREAM = requests_stream_key("ecorp")


def _write(call_id, text="x"):
    return AIMessage(content="", tool_calls=[{"name": "save_note", "args": {"text": text}, "id": call_id}])


class _World:
    """A paused turn, its graph, and every time the write was called: what with, and under which call id."""

    def __init__(self, monkeypatch, *answers):
        self.saved: list[str] = []
        self.calls: list[str] = []

        @tool
        async def save_note(text: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> str:
            """Save a note."""
            self.saved.append(text)
            self.calls.append(tool_call_id)
            return "saved"

        manifest = AgentManifest(name="notes", system_prompt="You keep notes.", prefetch="never", suggest_followups=False)
        self.graph = build_graph(GraphDeps(llm=queue_llm(*answers), cache_get=_never), manifest=manifest, domain=Domain([save_note], {"save_note": "mutating"}))

        async def this_graph(*args, **kwargs):
            return self.graph

        monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)
        self.redis = FakeRedis()

    async def pause(self, text="note x") -> str:
        events = [e async for e in stream_module.astream_events_turn(text, THREAD, TEST_CTX)]
        assert events[-1]["type"] == "approval_required"
        return events[-1]["approval_id"]

    async def answer_until(self, approval_id, last_seen: str) -> None:
        """The first worker: carries out the answer and dies right after `last_seen`."""
        async with aclosing(stream_module.astream_events_resume(THREAD, approved=True, ctx=TEST_CTX, approval_id=approval_id)) as events:
            async for event in events:
                if event["type"] == last_seen:
                    return

    async def reclaim(self, approval_id) -> tuple[str, list[dict]]:
        """The reclaim of that resume job: what it is republished as, and what running that publishes."""
        job = {"kind": "resume", "request_id": "r1", "thread_id": THREAD, "approved": True, "ctx": TEST_CTX, **({"approval_id": approval_id} if approval_id else {})}
        await agent_worker._handle_reclaimed_job(self.redis, "1-0", {"payload": json.dumps(job)}, graph=self.graph, domain="ecorp")
        entry_id, fields = self.redis.streams[STREAM][-1]
        kind = json.loads(fields["payload"])["kind"]
        await agent_worker.process_request(self.redis, entry_id, fields, domain="ecorp")
        published = [json.loads(f["payload"]) for _, f in self.redis.streams[results_stream_key("r1")]]
        return kind, [e for e in published if e["type"] != "status"]


async def _never(*args, **kwargs):
    return None


def _text(events):
    return "".join(e.get("content", "") for e in events if e["type"] == "token")


async def test_after_the_calls_result_was_saved_the_turn_is_finished_and_the_call_is_not_made_again(monkeypatch):
    world = _World(monkeypatch, _write("c1"), AIMessage(content=ANSWER), AIMessage(content=ANSWER))
    approval_id = await world.pause()
    await world.answer_until(approval_id, "token")  # it died while the answer was being written

    kind, events = await world.reclaim(approval_id)

    assert kind == "turn_continue"
    assert [events[0]["type"], events[-1]["type"]] == ["retry", "done"] and _text(events) == ANSWER
    assert world.saved == ["x"], "the approved write ran once"


async def test_a_call_whose_result_was_not_yet_saved_is_made_again_under_the_same_id(monkeypatch):
    """The window the repeat guard is for: `idempotent()` and the row's unique `tool_call_id` both key on this id (Principle IV)."""
    world = _World(monkeypatch, _write("c1"), AIMessage(content=ANSWER))
    approval_id = await world.pause()
    await world.answer_until(approval_id, "tool_end")  # announced before the node's result is checkpointed

    kind, events = await world.reclaim(approval_id)

    assert (kind, events[-1]["type"], _text(events)) == ("turn_continue", "done", ANSWER)
    assert world.calls == ["c1", "c1"]


async def test_a_turn_that_had_finished_gives_its_answer_again(monkeypatch):
    world = _World(monkeypatch, _write("c1"), AIMessage(content=ANSWER))
    approval_id = await world.pause()
    await world.answer_until(approval_id, "done")

    kind, events = await world.reclaim(approval_id)

    assert (kind, events[-1]["type"], _text(events), world.saved) == ("turn_continue", "done", ANSWER, ["x"])


async def test_a_second_pause_the_dead_worker_never_reported_is_shown(monkeypatch):
    world = _World(monkeypatch, _write("c1", "first"), _write("c2", "second"))
    approval_id = await world.pause()
    await world.answer_until(approval_id, "approval_required")

    kind, events = await world.reclaim(approval_id)

    assert [e["type"] for e in events] == ["retry", "approval_required"], "it used to say nothing had been decided, after the first note was saved"
    assert events[-1]["approval_id"] != approval_id and events[-1]["items"][0]["call_id"] == "c2"
    assert (kind, world.saved) == ("turn_continue", ["first"]), "the second write still waits for a person"


async def test_an_answer_not_yet_taken_is_answered(monkeypatch):
    world = _World(monkeypatch, _write("c1"), AIMessage(content=ANSWER))
    approval_id = await world.pause()

    kind, events = await world.reclaim(approval_id)

    assert (kind, events[-1]["type"], world.saved) == ("resume", "done", ["x"])


@pytest.mark.parametrize("recorded", ["apr_of_another_turn", None])
async def test_nothing_is_continued_when_the_answered_pause_is_not_the_current_turns(monkeypatch, recorded):
    """The dead worker's turn was followed by another: continuing would run on a turn this answer never belonged to."""
    world = _World(monkeypatch, _write("c1"), AIMessage(content=ANSWER), AIMessage(content=ANSWER))
    await world.answer_until(await world.pause(), "token")

    kind, events = await world.reclaim(recorded)

    assert kind == "resume" and events[0]["code"] == "checkpoint_lost"
