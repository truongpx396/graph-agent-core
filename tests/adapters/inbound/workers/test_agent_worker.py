"""Tests for app/adapters/inbound/workers/agent_worker.py's process_request — the Redis Streams
consumer side of GRAPH_PATTERNS.md pattern 43, dispatching by
`payload["kind"]` (`"turn"` | `"turn_continue"` | `"resume"` | `"cancel"`).
Reuses tests/adapters/outbound/redis/test_queue.py's FakeRedis; the actual graph-running
functions (`astream_events_turn`/`astream_events_continue_turn`/
`astream_events_resume`/`cancel_run`) are monkeypatched so these never touch
a real graph/LLM.
"""
import asyncio
import json
import logging
import os
import signal
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as redis_module
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.adapters.inbound.workers import agent_worker, streams
from app.adapters.inbound.workers.streams import dead_letter_stream_key, publish_result
from app.adapters.outbound.redis.queue import set_cancel_flag
from app.agent.graph.messages import RETRY_ARTIFACT_KEY
from app.agent.runtime.core import current_domain
from app.core import metrics
from app.ports.outbound.jobs import (
    CONSUMER_GROUP,
    JOB_WITHDRAWN,
    THREAD_LOCK_TTL_SECONDS,
    job_claim_key,
    requests_stream_key,
    results_stream_key,
    thread_lock_key,
)
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.conftest import metric_value as _count
from tests.fakes.json_logs import json_logs

REQUESTS_STREAM = requests_stream_key("ecorp")  # most of this module runs jobs as the "ecorp" domain


def _process(client, entry_id, fields):
    return agent_worker.process_request(client, entry_id, fields, domain="ecorp")


def _reclaim(client, entry_id, fields, *, graph):
    return agent_worker._handle_reclaimed_job(client, entry_id, fields, graph=graph, domain="ecorp")


def _published(client, request_id):
    """What a job's handler published: every event on its results stream but the worker's own "started" (TestTheClientIsToldAWorkerTookTheJob)."""
    events = [json.loads(f["payload"]) for _, f in client.streams[results_stream_key(request_id)]]
    return [event for event in events if event["type"] != "status"]


def _entry(
    kind="turn",
    request_id="r1",
    text="hi",
    thread_id="t1",
    ctx=None,
    require_approval=False,
    images=None,
    approved=True,
    unattended=False,
    autonomous=False,
):
    ctx = ctx or {"tenant": "ecorp", "principal": "p1", "claims": {}}
    if kind == "turn":
        payload = {
            "kind": "turn",
            "request_id": request_id,
            "text": text,
            "thread_id": thread_id,
            "ctx": ctx,
            "require_approval": require_approval,
            "images": images or [],
            "unattended": unattended,
            "autonomous": autonomous,
        }
    elif kind == "resume":
        payload = {
            "kind": "resume",
            "request_id": request_id,
            "thread_id": thread_id,
            "approved": approved,
            "ctx": ctx,
        }
    elif kind == "cancel":
        payload = {"kind": "cancel", "request_id": request_id, "thread_id": thread_id, "ctx": ctx}
    else:
        payload = {"kind": kind, "request_id": request_id, "thread_id": thread_id, "ctx": ctx}
        if unattended:
            payload["unattended"] = True
    # A job a test hands to the reclaim code without adding it to the stream must not share an id with the entry that is republished (an ack now
    # removes the entry by id; real Redis never repeats one). FakeRedis's own ids are millisecond timestamps, which "0-1" never is.
    return "0-1", {"payload": json.dumps(payload)}


class TestProcessRequestTurn:
    async def test_publishes_every_yielded_event_and_acks(self, monkeypatch):
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "token", "content": "Hel"}
            yield {"type": "token", "content": "lo"}
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r1")

        await _process(client, entry_id, fields)

        events = _published(client, "r1")
        assert events == [
            {"type": "token", "content": "Hel"},
            {"type": "token", "content": "lo"},
            {"type": "done"},
        ]
        assert client.acked == [entry_id]

    async def test_a_missing_kind_field_defaults_to_turn(self, monkeypatch):
        """Backward compatibility: any payload published before `kind`
        existed (or any future producer that forgets it) is still a
        `"turn"` job, not a dispatch error."""
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r1")
        del fields["payload"]
        fields["payload"] = json.dumps(
            {
                "request_id": "r1",
                "text": "hi",
                "thread_id": "t1",
                "ctx": {"tenant": "ecorp", "principal": "p1", "claims": {}},
                "require_approval": False,
                "images": [],
            }
        )

        await _process(client, entry_id, fields)

        events = _published(client, "r1")
        assert events == [{"type": "done"}]

    async def test_clears_any_stale_cancel_flag_before_starting(self, monkeypatch):
        """A flag left over from a PRIOR turn on this thread_id (e.g. /chat/cancel raced with that turn already
        finishing on its own) must not spuriously cancel this brand-new one.
        """
        from app.adapters.inbound.workers.streams import is_cancelled
        from app.adapters.outbound.redis.queue import set_cancel_flag

        seen_cancelled = []

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            seen_cancelled.append(await cancel_check())
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r1", thread_id="t1")

        async def _run():
            await set_cancel_flag(client, "t1")
            await _process(client, entry_id, fields)
            return await is_cancelled(client, "t1")

        # Also confirm the flag reads back False directly, independent of
        # what the fake turn observed.
        still_cancelled_after = await _run()
        assert seen_cancelled == [False]
        assert still_cancelled_after is False

    async def test_passes_a_working_cancel_check_bound_to_the_thread_id(self, monkeypatch):
        from app.adapters.outbound.redis.queue import set_cancel_flag

        captured = {}

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            captured["cancel_check"] = cancel_check
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r1", thread_id="t1")

        async def _run():
            await _process(client, entry_id, fields)
            # Set the flag AFTER the turn "finished" (fake) — proves the
            # captured cancel_check reads live state, not a snapshot.
            await set_cancel_flag(client, "t1")
            return await captured["cancel_check"]()

        assert await _run() is True

    async def test_passes_the_decoded_payload_fields_through(self, monkeypatch):
        captured = {}

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            captured.update(text=text, thread_id=thread_id, ctx=ctx, require_approval=require_approval)
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "p9", "claims": {}}
        entry_id, fields = _entry(text="what is 2+2?", thread_id="t9", ctx=ctx, require_approval=True)

        await _process(client, entry_id, fields)

        assert captured == {
            "text": "what is 2+2?",
            "thread_id": "t9",
            "ctx": ctx,
            "require_approval": True,
        }

    async def test_passes_images_through_when_attached(self, monkeypatch):
        captured = {}

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            captured["images"] = images
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r4", images=["https://example.com/cat.png"])

        await _process(client, entry_id, fields)

        assert captured["images"] == ["https://example.com/cat.png"]

    async def test_no_images_attached_passes_none_not_an_empty_list(self, monkeypatch):
        """_build_human_content (app/agent/runtime/stream.py) treats an empty list the
        same as None, but keeping the distinction here means a future
        reader can tell "no image was ever attached" from "an empty list
        was explicitly sent" by reading the call, not by re-deriving it."""
        captured = {}

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            captured["images"] = images
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r5")

        await _process(client, entry_id, fields)

        assert captured["images"] is None

    async def test_a_failure_is_logged_with_where_it_was_raised_and_not_what_it_said(self, monkeypatch, caplog):
        """The class alone cannot say where a bare IndexError came from (it could not be traced in #171's CI);
        the message cannot be logged (pattern 30), so the origin is: file, line and function, innermost in `app/`."""

        async def failing_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            raise IndexError("list index out of range, in internal-db-host.example")
            yield  # pragma: no cover - makes this a generator

        monkeypatch.setattr(agent_worker, "astream_events_turn", failing_turn)
        entry_id, fields = _entry(request_id="r9")

        with caplog.at_level(logging.WARNING, logger="app.adapters.inbound.workers.agent_worker"):
            await _process(FakeRedis(), entry_id, fields)

        (record,) = [r for r in caplog.records if r.getMessage() == "agent_worker_turn_failed"]
        assert record.error_class == "IndexError"
        assert record.origin.startswith("app/adapters/inbound/workers/agent_worker.py:")
        assert "internal-db-host" not in record.origin and "out of range" not in record.origin

    async def test_a_failure_publishes_an_error_event_and_still_acks(self, monkeypatch):
        async def failing_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            raise RuntimeError("could not connect to internal-db-host.example:5432")
            yield  # pragma: no cover - unreachable, makes this a generator

        monkeypatch.setattr(agent_worker, "astream_events_turn", failing_turn)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r2")

        await _process(client, entry_id, fields)

        events = _published(client, "r2")
        assert len(events) == 1
        error = events[0]
        assert error["type"] == "error"
        # Real defect (fixed): this used to be {"type": "error", "content": str(exc)} — the
        # raw exception text, with no ErrorCode envelope, forwarded to the caller.
        assert error["code"] == "internal"
        assert "internal-db-host" not in json.dumps(error)
        assert error["details"] == {"error_class": "RuntimeError", "kind": "failed"}
        assert client.acked == [entry_id]


class TestAWithdrawnJobIsNotRun:
    @pytest.mark.parametrize("kind", ["turn", "resume", "cancel"])
    async def test_nothing_runs_nothing_is_written_and_the_job_is_gone(self, monkeypatch, kind):
        for entry_point in ("astream_events_turn", "astream_events_resume", "cancel_run"):
            monkeypatch.setattr(agent_worker, entry_point, TestAWithdrawnJobIsNotRun._never)
        client = FakeRedis()
        await client.set(job_claim_key("r1"), JOB_WITHDRAWN)
        entry_id, fields = _entry(kind=kind, request_id="r1")

        await _process(client, entry_id, fields)

        assert results_stream_key("r1") not in client.streams and client.acked == [entry_id]
        assert thread_lock_key("t1") not in client.kv, "the conversation is free"

    @staticmethod
    def _never(*args, **kwargs):
        raise AssertionError("a withdrawn job was run")


class TestProcessRequestTurnContinue:
    """`"turn_continue"` is never produced by a real producer — only by `_handle_reclaimed_job` flipping a
    reclaimed `"turn"`'s own kind before republishing (see that function's and `_classify_reclaimed_turn`'s
    own docstrings).
    """

    async def test_dispatches_to_astream_events_continue_turn_with_the_right_args(self, monkeypatch):
        captured = {}

        async def fake_continue(thread_id, ctx, cancel_check=None):
            captured.update(thread_id=thread_id, ctx=ctx)
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_continue_turn", fake_continue)
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "p1", "claims": {}}
        entry_id, fields = _entry(kind="turn_continue", request_id="r10", thread_id="t10", ctx=ctx)

        await _process(client, entry_id, fields)

        assert captured == {"thread_id": "t10", "ctx": ctx}
        events = _published(client, "r10")
        assert events == [{"type": "retry"}, {"type": "done"}]
        assert client.acked == [entry_id]

    async def test_the_reader_is_told_to_discard_what_the_dead_worker_sent(self, monkeypatch):
        """The continued run writes the interrupted answer again. With no `retry` a reader showed "There There is nothing urgent" (pattern 124)."""

        async def fake_continue(thread_id, ctx, cancel_check=None):
            yield {"type": "token", "content": "There is nothing urgent."}
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_continue_turn", fake_continue)
        client = FakeRedis()
        await publish_result(client, "r12", {"type": "token", "content": "There "})  # all the first worker managed to send
        entry_id, fields = _entry(kind="turn_continue", request_id="r12", thread_id="t12")

        await _process(client, entry_id, fields)

        assert [event["type"] for event in _published(client, "r12")] == ["token", "retry", "token", "done"]

    async def test_a_continue_failure_publishes_an_error_and_still_acks(self, monkeypatch):
        async def failing_continue(thread_id, ctx, cancel_check=None):
            raise RuntimeError("checkpoint gone")
            yield  # pragma: no cover

        monkeypatch.setattr(agent_worker, "astream_events_continue_turn", failing_continue)
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn_continue", request_id="r11", thread_id="t11")

        await _process(client, entry_id, fields)

        events = _published(client, "r11")
        assert len(events) == 1
        assert events[0]["type"] == "error"
        assert events[0]["code"] == "internal"
        assert "checkpoint gone" not in json.dumps(events[0])
        assert client.acked == [entry_id]


class TestUnattendedJobs:
    """A job published with `unattended=True` (the Telegram channel: nobody to show an approval to) must run
    through the decline loop wherever the worker runs it.
    """

    @staticmethod
    def _refuse(name):
        async def refuse(*args, **kwargs):
            raise AssertionError(f"{name} is the attended path; an unattended job must not take it")
            yield  # pragma: no cover

        return refuse

    @pytest.mark.parametrize("unattended", [False, True])
    async def test_only_an_attended_turn_is_told_it_was_asked_to_run_autonomously(self, monkeypatch, unattended):
        told = []

        async def attended(*args, autonomous=False, **kwargs):
            told.append(("attended", autonomous))
            yield {"type": "done"}

        async def alone(text, thread_id, ctx, require_approval=False, read_only=False, images=None):  # no way to be told
            told.append(("unattended", None))
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", attended)
        monkeypatch.setattr(agent_worker, "astream_events_turn_unattended", alone)

        await _process(FakeRedis(), *_entry(request_id="r21", autonomous=True, unattended=unattended))

        assert told == [("unattended", None) if unattended else ("attended", True)]

    async def test_an_unattended_turn_runs_through_the_decline_loop(self, monkeypatch):
        captured = {}

        async def fake_unattended(text, thread_id, ctx, require_approval=False, read_only=False, images=None):
            captured.update(text=text, thread_id=thread_id, ctx=ctx, require_approval=require_approval)
            yield {"type": "token", "content": "No, I can't do that."}
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn_unattended", fake_unattended)
        monkeypatch.setattr(agent_worker, "astream_events_turn", self._refuse("astream_events_turn"))
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "telegram:42", "claims": {}}
        entry_id, fields = _entry(
            request_id="r20", text="save a note", thread_id="telegram:7", ctx=ctx, unattended=True
        )

        await _process(client, entry_id, fields)

        assert captured == {
            "text": "save a note",
            "thread_id": "telegram:7",
            "ctx": ctx,
            "require_approval": False,
        }
        events = _published(client, "r20")
        assert events == [{"type": "token", "content": "No, I can't do that."}, {"type": "done"}]
        assert client.acked == [entry_id]

    async def test_an_unattended_continue_runs_through_the_decline_loop_too(self, monkeypatch):
        captured = {}

        async def fake_continue_unattended(thread_id, ctx):
            captured.update(thread_id=thread_id, ctx=ctx)
            yield {"type": "done"}

        monkeypatch.setattr(
            agent_worker, "astream_events_continue_turn_unattended", fake_continue_unattended
        )
        monkeypatch.setattr(
            agent_worker, "astream_events_continue_turn", self._refuse("astream_events_continue_turn")
        )
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn_continue", request_id="r21", thread_id="telegram:7", unattended=True)

        await _process(client, entry_id, fields)

        assert captured["thread_id"] == "telegram:7"
        events = _published(client, "r21")
        assert events == [{"type": "retry"}, {"type": "done"}]

    async def test_a_job_with_no_flag_stays_on_the_attended_path(self, monkeypatch):
        """The HTTP API's jobs, and any entry published before the flag existed."""

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "approval_required", "tool_calls": []}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        monkeypatch.setattr(
            agent_worker, "astream_events_turn_unattended", self._refuse("astream_events_turn_unattended")
        )
        client = FakeRedis()
        _, fields = _entry(request_id="r22")
        payload = json.loads(fields["payload"])
        del payload["unattended"]
        entry_id = "1-0"

        await _process(client, entry_id, {"payload": json.dumps(payload)})

        events = _published(client, "r22")
        assert events == [{"type": "approval_required", "tool_calls": []}]

    @pytest.mark.parametrize(
        ("messages", "expected_kind"),
        [
            ([], "turn"),  # nothing checkpointed yet: restart the turn
            ([HumanMessage(content="hi"), ToolMessage(content="ok", name="add_note", tool_call_id="c1")], "turn_continue"),
        ],
        ids=["retried fresh", "continued"],
    )
    async def test_a_reclaimed_unattended_turn_is_retried_unattended(self, monkeypatch, messages, expected_kind):
        """The flag rides on the payload through `republish_job`, so the retry — whichever way
        `_classify_reclaimed_turn` chose to run it — reaches the worker still unattended."""
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r23", thread_id="telegram:7", unattended=True)
        graph = FakeGraph({"telegram:7": messages} if messages else {})

        await _reclaim(client, entry_id, fields, graph=graph)

        (republished,) = client.streams[REQUESTS_STREAM]
        payload = json.loads(republished[1]["payload"])
        assert payload["kind"] == expected_kind
        assert payload["unattended"] is True

        # ...and the worker that picks the retry up takes the unattended entry point.
        reached = []

        async def fake_turn_unattended(*args, **kwargs):
            reached.append("turn")
            yield {"type": "done"}

        async def fake_continue_unattended(*args, **kwargs):
            reached.append("turn_continue")
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn_unattended", fake_turn_unattended)
        monkeypatch.setattr(agent_worker, "astream_events_continue_turn_unattended", fake_continue_unattended)
        monkeypatch.setattr(agent_worker, "astream_events_turn", self._refuse("astream_events_turn"))
        monkeypatch.setattr(
            agent_worker, "astream_events_continue_turn", self._refuse("astream_events_continue_turn")
        )
        await _process(client, republished[0], republished[1])

        assert reached == [expected_kind]


class TestProcessRequestResume:
    async def test_dispatches_to_astream_events_resume_with_the_right_args(self, monkeypatch):
        captured = {}

        async def fake_resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
            captured.update(thread_id=thread_id, approved=approved, ctx=ctx)
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_resume", fake_resume)
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "p1", "claims": {}}
        entry_id, fields = _entry(kind="resume", request_id="r6", thread_id="t6", ctx=ctx, approved=False)

        await _process(client, entry_id, fields)

        assert captured == {"thread_id": "t6", "approved": False, "ctx": ctx}
        events = _published(client, "r6")
        assert events == [{"type": "done"}]
        assert client.acked == [entry_id]

    async def test_passes_a_working_cancel_check_bound_to_the_thread_id(self, monkeypatch):
        """A12: without this, `POST /chat/cancel` after an approval set a flag
        nothing polled — the approved tool and everything after it ran on."""
        from app.adapters.outbound.redis.queue import set_cancel_flag

        captured = {}

        async def fake_resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
            captured["cancel_check"] = cancel_check
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_resume", fake_resume)
        client = FakeRedis()
        entry_id, fields = _entry(kind="resume", request_id="r6", thread_id="t6")

        await _process(client, entry_id, fields)

        assert captured["cancel_check"] is not None, "the resume must be cancellable"
        assert await captured["cancel_check"]() is False
        # Read live, not snapshotted: a cancel pressed WHILE the approved tool runs lands here.
        await set_cancel_flag(client, "t6")
        assert await captured["cancel_check"]() is True

    async def test_clears_a_stale_cancel_flag_before_starting(self, monkeypatch):
        """A flag left from the *streaming* phase that led to this pause (a /chat/cancel that raced the turn
        pausing on its own) must not cancel the approval the user has since given — the later action is the
        user's intent.
        """
        from app.adapters.outbound.redis.queue import set_cancel_flag

        seen_cancelled = []

        async def fake_resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
            seen_cancelled.append(await cancel_check())
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_resume", fake_resume)
        client = FakeRedis()
        entry_id, fields = _entry(kind="resume", request_id="r6", thread_id="t6")

        await set_cancel_flag(client, "t6")
        await _process(client, entry_id, fields)

        assert seen_cancelled == [False]

    async def test_a_resume_failure_publishes_an_error_and_still_acks(self, monkeypatch):
        async def failing_resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
            raise RuntimeError("checkpoint gone")
            yield  # pragma: no cover

        monkeypatch.setattr(agent_worker, "astream_events_resume", failing_resume)
        client = FakeRedis()
        entry_id, fields = _entry(kind="resume", request_id="r7")

        await _process(client, entry_id, fields)

        events = _published(client, "r7")
        assert len(events) == 1
        assert events[0]["type"] == "error"
        assert events[0]["code"] == "internal"
        assert "checkpoint gone" not in json.dumps(events[0])
        assert client.acked == [entry_id]


class TestTheClientIsToldAWorkerTookTheJob:
    """The "started" status (specs/025): published when a worker takes a turn or a resume, before anything runs."""

    @staticmethod
    def _all(client, request_id="r1"):
        return [json.loads(f["payload"]) for _, f in client.streams[results_stream_key(request_id)]]

    @pytest.mark.parametrize(
        ("kind", "entry_point"),
        [("turn", "astream_events_turn"), ("turn_continue", "astream_events_continue_turn"), ("resume", "astream_events_resume")],
    )
    async def test_started_comes_before_anything_the_job_runs_and_names_no_host(self, monkeypatch, kind, entry_point):
        client = FakeRedis()
        seen_when_run = []

        async def fake_stream(*args, **kwargs):
            seen_when_run.extend(event["type"] for event in self._all(client))
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, entry_point, fake_stream)

        await _process(client, *_entry(kind=kind))

        assert seen_when_run == ["status"]
        started, *rest = self._all(client)
        assert (started["type"], started["state"]) == ("status", "started")
        assert [event["type"] for event in rest] == (["retry", "done"] if kind == "turn_continue" else ["done"])
        assert started["worker"] == agent_worker.WORKER_LABEL and agent_worker.socket.gethostname() not in started["worker"]
        assert agent_worker.CONSUMER_NAME.endswith(started["worker"].removeprefix("w-")), "the logs can be matched to what the client was told"

    async def test_a_stop_pressed_the_moment_the_client_is_told_is_not_erased(self, monkeypatch):
        """A worker clears a stale cancel flag when it takes a job. Told first and cleared after, the stop a client sends on seeing "started"
        was dropped and the turn ran on."""
        client = FakeRedis()
        original = agent_worker.publish_result
        stopped = []

        async def stop_on_started(redis_client, request_id, event):
            await original(redis_client, request_id, event)
            if event.get("state") == "started":
                await redis_client.set("agent:cancel:t1", "1")

        async def turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            stopped.append(await cancel_check())
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "publish_result", stop_on_started)
        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)

        await _process(client, *_entry())

        assert stopped == [True]

    async def test_a_cancel_job_has_no_status(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "cancel_run", AsyncMock(return_value=True))
        client = FakeRedis()

        await _process(client, *_entry(kind="cancel"))

        assert [event["type"] for event in self._all(client)] == ["error"]

    async def test_a_job_turned_away_from_a_busy_conversation_never_says_started(self, monkeypatch):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "another-job")

        await _process(client, *_entry())

        assert [(event["type"], event.get("code")) for event in self._all(client)] == [("error", "thread_busy")]


def _queued_at(entry, at):
    """The job as the API publishes it: stamped with when it was queued."""
    entry_id, fields = entry
    return entry_id, {"payload": json.dumps({**json.loads(fields["payload"]), "enqueued_at": at})}


class TestAStopPressedWhileTheJobWaited:
    """A worker removed every stop flag as it took a job, so a stop pressed while the turn was still queued did nothing: the turn ran anyway once a
    worker was free (specs/025). The flag now holds when the stop was pressed."""

    @staticmethod
    def _stopped_after_queueing(monkeypatch, entry_point):
        ran = []

        async def fake_stream(*args, **kwargs):
            ran.append(kwargs)
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, entry_point, fake_stream)
        return ran

    async def test_a_turn_stopped_while_queued_is_not_run_and_ends_cancelled(self, monkeypatch):
        ran = self._stopped_after_queueing(monkeypatch, "astream_events_turn")
        client = FakeRedis()
        queued = time.time()
        await set_cancel_flag(client, "t1")  # pressed while no worker was free
        before = _count(metrics.agent_requests_total, outcome="cancelled")

        await _process(client, *_queued_at(_entry(), queued))

        assert ran == []
        assert [(e["type"], e["code"]) for e in _published(client, "r1")] == [("error", "cancelled")]
        assert _count(metrics.agent_requests_total, outcome="cancelled") == before + 1

    async def test_a_stop_from_before_the_job_was_queued_is_stale_and_removed(self, monkeypatch):
        ran = self._stopped_after_queueing(monkeypatch, "astream_events_turn")
        client = FakeRedis()
        await set_cancel_flag(client, "t1")

        await _process(client, *_queued_at(_entry(), time.time() + 1))

        assert len(ran) == 1 and await streams.is_cancelled(client, "t1") is False

    async def test_the_message_sent_after_a_stopped_one_runs(self, monkeypatch):
        """The flag a stopped job left is older than the next job."""
        ran = self._stopped_after_queueing(monkeypatch, "astream_events_turn")
        client = FakeRedis()
        queued = time.time()
        await set_cancel_flag(client, "t1")
        await _process(client, *_queued_at(_entry(), queued))

        await _process(client, *_queued_at(_entry(request_id="r2"), time.time() + 1))

        assert len(ran) == 1 and _published(client, "r2") == [{"type": "done"}]

    async def test_a_resume_stopped_while_queued_runs_nothing_and_does_not_leave_the_conversation_paused(self, monkeypatch):
        ran = self._stopped_after_queueing(monkeypatch, "astream_events_resume")
        cancel_run = AsyncMock(return_value=True)
        monkeypatch.setattr(agent_worker, "cancel_run", cancel_run)
        client = FakeRedis()
        queued = time.time()
        await set_cancel_flag(client, "t1")

        await _process(client, *_queued_at(_entry(kind="resume"), queued))

        assert ran == [], "the approved call must not run after the person pressed stop"
        cancel_run.assert_awaited_once()
        assert cancel_run.await_args.args[0] == "t1"
        assert [(e["type"], e["code"]) for e in _published(client, "r1")] == [("error", "cancelled")]

    async def test_a_continued_turn_keeps_the_flag_up_so_its_first_check_stops_it_and_tidies_the_thread(self, monkeypatch):
        checks = []

        async def fake_continue(thread_id, ctx, cancel_check=None):
            checks.append(await cancel_check())
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_continue_turn", fake_continue)
        client = FakeRedis()
        queued = time.time()
        await set_cancel_flag(client, "t1")

        await _process(client, *_queued_at(_entry(kind="turn_continue"), queued))

        assert checks == [True]


class TestAResumeAnswersOnlyThePauseItWasGiven:
    """A reclaimed resume is run again. If its first run had reached a LATER pause before the worker died, it approved that one, which nobody had been
    shown (constitution Principle II). The worker remembers which pause the job found."""

    @staticmethod
    def _resumes(monkeypatch, pending):
        answered = []

        async def fake_resume(thread_id, *, approved, ctx, approval_id=None, cancel_check=None):
            answered.append(approval_id)
            yield {"type": "done"}

        async def get_pending(thread_id):
            return pending[0] and {"approval_id": pending[0]}

        monkeypatch.setattr(agent_worker, "astream_events_resume", fake_resume)
        monkeypatch.setattr(agent_worker, "get_pending_approval", get_pending)
        return answered

    async def test_a_job_run_again_answers_the_pause_it_first_found_not_the_one_waiting_now(self, monkeypatch):
        pending = ["apr_first"]
        answered = self._resumes(monkeypatch, pending)
        client = FakeRedis()
        await _process(client, *_entry(kind="resume"))
        pending[0] = "apr_later"  # the first run reached another pause, then the worker died before its ack

        await _process(client, *_entry(kind="resume"))

        assert answered == ["apr_first", "apr_first"]

    async def test_the_clients_own_id_is_the_one_answered(self, monkeypatch):
        answered = self._resumes(monkeypatch, ["apr_now"])
        entry_id, fields = _entry(kind="resume")
        fields["payload"] = json.dumps({**json.loads(fields["payload"]), "approval_id": "apr_shown"})

        await _process(FakeRedis(), entry_id, fields)

        assert answered == ["apr_shown"]

    async def test_with_nothing_pending_there_is_no_id_and_the_resume_says_so_itself(self, monkeypatch):
        answered = self._resumes(monkeypatch, [None])

        await _process(FakeRedis(), *_entry(kind="resume"))

        assert answered == [None]


class TestTheStreamIsClosedBeforeAPublishFailureIsSeen:
    """`publish_result` can fail mid-loop (a Redis blip), or the task can be cancelled while it
    awaits the publish. A bare `async for` leaves the generator open when its loop is left that
    way, so the stream's own cleanup (finishing the trace, recording the turn as abandoned,
    releasing the budget hold) ran a loop turn AFTER the worker had already handled the failure.
    Checked straight after the failure surfaces, with no loop turn in between."""

    @pytest.mark.parametrize(
        ("handler", "entry_point", "unattended"),
        [
            ("_process_turn", "astream_events_turn", False),
            ("_process_turn", "astream_events_turn_unattended", True),
            ("_process_turn_continue", "astream_events_continue_turn", False),
            ("_process_turn_continue", "astream_events_continue_turn_unattended", True),
            ("_process_resume", "astream_events_resume", False),
        ],
    )
    async def test_every_handler_closes_its_stream_when_publishing_fails(
        self, monkeypatch, handler, entry_point, unattended
    ):
        closed = []

        async def fake_stream(*args, **kwargs):
            try:
                yield {"type": "token", "content": "Hel"}
                yield {"type": "done"}
            finally:
                closed.append(True)

        async def failing_publish(client, request_id, event):
            if event["type"] != "status":  # "started" lands; the failure is in the middle of the turn's own events
                raise ConnectionError("redis went away")

        async def release_lock():
            return None

        monkeypatch.setattr(agent_worker, entry_point, fake_stream)
        monkeypatch.setattr(agent_worker, "publish_result", failing_publish)
        payload = {
            "thread_id": "t1",
            "text": "hi",
            "approved": True,
            "ctx": {"tenant": "ecorp", "principal": "p1", "claims": {}},
            "unattended": unattended,
        }

        with pytest.raises(ConnectionError):
            await getattr(agent_worker, handler)(FakeRedis(), "r1", payload, release_lock)

        assert closed == [True]


class TestProcessRequestCancel:
    async def test_a_successful_cancel_publishes_a_cancelled_error_event(self, monkeypatch):
        captured = {}

        async def fake_cancel_run(thread_id, ctx):
            captured.update(thread_id=thread_id, ctx=ctx)
            return True

        monkeypatch.setattr(agent_worker, "cancel_run", fake_cancel_run)
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "p1", "claims": {}}
        entry_id, fields = _entry(kind="cancel", request_id="r8", thread_id="t8", ctx=ctx)

        await _process(client, entry_id, fields)

        assert captured == {"thread_id": "t8", "ctx": ctx}
        events = _published(client, "r8")
        assert len(events) == 1
        assert events[0]["type"] == "error"
        assert events[0]["code"] == "cancelled"
        assert client.acked == [entry_id]

    async def test_nothing_to_cancel_publishes_a_plain_done(self, monkeypatch):
        """cancel_run returns False when nothing was paused (e.g. the
        thread is actively streaming instead, handled by the separate
        cancel-flag mechanism, not this job) — reported as a quiet "done,"
        not an error, since nothing actually went wrong."""

        async def fake_cancel_run(thread_id, ctx):
            return False

        monkeypatch.setattr(agent_worker, "cancel_run", fake_cancel_run)
        client = FakeRedis()
        entry_id, fields = _entry(kind="cancel", request_id="r9")

        await _process(client, entry_id, fields)

        events = _published(client, "r9")
        assert events == [{"type": "done"}]
        assert client.acked == [entry_id]


class TestProcessRequestCompact:
    async def test_the_job_runs_the_compaction_on_its_thread_and_publishes_what_it_says(self, monkeypatch):
        captured = {}

        async def fake_compact(thread_id, ctx, cancel_check=None):
            captured.update(thread_id=thread_id, ctx=ctx)
            yield {"type": "compacted"}
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_compact", fake_compact)
        client = FakeRedis()
        ctx = {"tenant": "ecorp", "principal": "p1", "claims": {}}
        entry_id, fields = _entry(kind="compact", request_id="r11", thread_id="t11", ctx=ctx)

        await _process(client, entry_id, fields)

        assert captured == {"thread_id": "t11", "ctx": ctx}
        assert _published(client, "r11") == [{"type": "compacted"}, {"type": "done"}]
        assert client.acked == [entry_id]


class TestProcessRequestUnknownKind:
    async def test_unknown_kind_publishes_an_error_and_still_acks(self):
        """A malformed/future-version payload must not silently hang or
        crash the worker loop — same "always ack, publish an error"
        contract as any other processing failure."""
        client = FakeRedis()
        entry_id, fields = _entry(kind="not-a-real-kind", request_id="r10")

        await _process(client, entry_id, fields)

        events = _published(client, "r10")
        assert len(events) == 1
        assert events[0]["type"] == "error"
        # The worker's own diagnostic ("unknown job kind: ...") is for the operator's logs, not
        # the caller: the caller gets the generic internal envelope.
        assert events[0]["code"] == "internal"
        assert "not-a-real-kind" not in json.dumps(events[0])
        assert client.acked == [entry_id]


class TestAnAcknowledgedJobLeavesTheStream:
    """`XACK` takes a job off the group's pending list and leaves it in the stream, so every message ever sent (text, attached
    images as data URIs) stayed in a 256 MB Redis (PRODUCTION_REVIEW.md R04, pattern 43). Every ack removes the entry as well."""

    async def _published(self, client, **entry_kwargs):
        entry_id = await client.xadd(REQUESTS_STREAM, _entry(**entry_kwargs)[1])
        response = await client.xreadgroup(CONSUMER_GROUP, agent_worker.CONSUMER_NAME, {REQUESTS_STREAM: ">"})
        return entry_id, response[0][1][0][1]

    async def test_a_finished_job_is_gone_from_the_requests_stream(self, monkeypatch):
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id, fields = await self._published(client, request_id="r-gone")

        await _process(client, entry_id, fields)

        assert entry_id in client.acked
        assert client.streams[REQUESTS_STREAM] == []

    async def test_a_failed_job_is_gone_too(self, monkeypatch):
        async def failing_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            raise RuntimeError("boom")
            yield  # pragma: no cover

        monkeypatch.setattr(agent_worker, "astream_events_turn", failing_turn)
        client = FakeRedis()
        entry_id, fields = await self._published(client, request_id="r-failed")

        await _process(client, entry_id, fields)

        assert client.streams[REQUESTS_STREAM] == []

    async def test_a_reclaimed_job_that_is_republished_leaves_only_its_new_entry(self):
        client = FakeRedis()
        entry_id, fields = await self._published(client, kind="cancel", request_id="r-retry")

        await _reclaim(client, entry_id, fields, graph=FakeGraph())

        remaining = client.streams[REQUESTS_STREAM]
        assert [eid for eid, _ in remaining] != [entry_id] and len(remaining) == 1
        assert json.loads(remaining[0][1]["payload"])[agent_worker.RECLAIM_ATTEMPTS_FIELD] == 1
        assert client.pipeline_runs[-1] == (True, ["xack", "xdel"]), "acknowledged and removed after the republish, in that order"

    async def test_a_reclaimed_job_that_is_dead_lettered_leaves_the_stream_and_stays_in_the_archive(self):
        client = FakeRedis()
        entry_id, fields = await self._published(client, kind="turn", request_id="r-dead", thread_id="t-dead")
        graph = FakeGraph({"t-dead": [HumanMessage(content="hi"), AIMessage(content="done")]})

        await _reclaim(client, entry_id, fields, graph=graph)

        assert client.streams[REQUESTS_STREAM] == []
        assert len(client.streams[dead_letter_stream_key(REQUESTS_STREAM)]) == 1


class TestRunLoop:
    async def test_processes_one_request_end_to_end_via_the_consumer_group(self, monkeypatch):
        """A thin proof that run()'s xreadgroup wiring actually delivers a
        published request to process_request — not a re-test of
        FakeRedis's own semantics (see tests/adapters/outbound/redis/test_queue.py for those)."""

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        monkeypatch.setattr(agent_worker, "init_graph_async", _noop_async)
        client = FakeRedis()
        monkeypatch.setattr(agent_worker, "get_client", lambda: client)

        async def _run_one_iteration():
            from app.adapters.inbound.workers.streams import ensure_consumer_group

            await ensure_consumer_group(client)
            entry_id, fields = _entry(request_id="r3")
            client.streams[REQUESTS_STREAM].append((entry_id, fields))
            response = await client.xreadgroup(
                CONSUMER_GROUP, agent_worker.CONSUMER_NAME, {REQUESTS_STREAM: ">"}, count=1
            )
            _, entries = response[0]
            for eid, f in entries:
                await _process(client, eid, f)

        await _run_one_iteration()

        events = _published(client, "r3")
        assert events == [{"type": "done"}]


class TestConcurrentDispatch:
    """run() no longer awaits process_request one job at a time — it acquires a semaphore slot, then
    asyncio.create_tasks _process_with_limit per entry (see run()'s own comments for why the semaphore is
    acquired BEFORE task creation, not inside it).
    """

    async def test_bounds_concurrency_and_actually_overlaps(self, monkeypatch):
        max_concurrency = 2
        num_jobs = 5
        current = 0
        peak = 0
        count_lock = asyncio.Lock()

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            nonlocal current, peak
            async with count_lock:
                current += 1
                peak = max(peak, current)
            await asyncio.sleep(0.05)  # long enough for siblings to overlap, short enough for a fast test
            async with count_lock:
                current -= 1
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        semaphore = asyncio.Semaphore(max_concurrency)

        async def _dispatch_all():
            tasks = []
            for i in range(num_jobs):
                # Distinct thread_ids: these jobs are meant to prove
                # WORKER-level concurrency (the semaphore bound), not
                # same-thread races — process_request's own per-thread
                # lock (TestSameThreadJobsAreSerialized below) would
                # otherwise reject every job but the first here and this
                # test would never reach peak == max_concurrency.
                entry_id, fields = _entry(request_id=f"r{i}", thread_id=f"t{i}")
                await semaphore.acquire()
                task = asyncio.create_task(
                    agent_worker._process_with_limit(client, entry_id, fields, semaphore, domain="ecorp")
                )
                tasks.append(task)
            await asyncio.gather(*tasks)

        await _dispatch_all()

        # Never exceeded the cap...
        assert peak <= max_concurrency
        # ...but genuinely reached it — proves siblings actually overlapped
        # in wall-clock time rather than running strictly one at a time
        # (which would leave peak == 1 no matter how many jobs ran).
        assert peak == max_concurrency
        assert len(client.acked) == num_jobs
        for i in range(num_jobs):
            events = _published(client, f"r{i}")
            assert events == [{"type": "done"}]


class TestTheThreadLockIsRenewedWhileAJobRuns:
    """The lock lived 2 x the turn's limit and was never renewed, but an unattended turn runs up to 1 + UNATTENDED_MAX_DECLINE_ROUNDS streams, each with its
    own limit: 240 s under a 120 s lock. After it expired a second job for the conversation could take it while the first was still writing checkpoints,
    which is the fork the lock exists to prevent (PRODUCTION_REVIEW.md R05, pattern 99)."""

    LOCK_KEY = "agent:lock:t1"

    async def _run(self, monkeypatch, turn, *, interval=0.01):
        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        monkeypatch.setattr(agent_worker, "LOCK_RENEW_INTERVAL_SECONDS", interval)
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r-lock")
        await _process(client, entry_id, fields)
        return client

    async def test_the_lock_is_renewed_for_as_long_as_the_turn_runs(self, monkeypatch):
        async def long_turn(text, thread_id, ctx, **kwargs):
            await asyncio.sleep(0.1)  # ten beats of the shortened interval: past any one lifetime
            yield {"type": "done"}

        client = await self._run(monkeypatch, long_turn)

        assert len(client.renewals) >= 3
        assert all(key == self.LOCK_KEY and ttl == THREAD_LOCK_TTL_SECONDS for key, ttl in client.renewals)
        assert self.LOCK_KEY not in client.kv, "released at the end, as before"

    async def test_no_renewal_task_outlives_the_job(self, monkeypatch):
        async def turn(text, thread_id, ctx, **kwargs):
            await asyncio.sleep(0.03)
            yield {"type": "done"}

        await self._run(monkeypatch, turn)
        await asyncio.sleep(0)

        assert [t for t in asyncio.all_tasks() if "_keep_lock_alive" in repr(t.get_coro())] == []

    async def test_the_renewal_stops_when_the_handler_releases_the_lock_ahead_of_its_terminal_event(self, monkeypatch):
        """The handler frees the lock BEFORE it publishes `done` (the ordering `process_request` measured); a renewal that outlived that would find
        the key gone and report a lock that was released on purpose as lost."""
        lost_before = _count(metrics.agent_thread_lock_lost_total)

        async def turn(text, thread_id, ctx, **kwargs):
            await asyncio.sleep(0.03)
            yield {"type": "done"}

        client = await self._run(monkeypatch, turn)
        renewals_when_done = len(client.renewals)
        await asyncio.sleep(0.05)

        assert len(client.renewals) == renewals_when_done, "nothing renews after the release"
        assert _count(metrics.agent_thread_lock_lost_total) == lost_before

    async def test_a_lock_that_is_gone_when_renewed_is_counted_and_the_turn_carries_on(self, monkeypatch):
        """Another job may now hold it. The turn is not killed (it may be nearly done, and a kill is its own mess); it is counted so a person can see it."""
        lost_before = _count(metrics.agent_thread_lock_lost_total)
        client = FakeRedis()

        async def turn(text, thread_id, ctx, **kwargs):
            client.kv.pop(self.LOCK_KEY, None)  # it expired, as it does under a stalled loop
            await asyncio.sleep(0.05)
            yield {"type": "token", "content": "still answering"}
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        monkeypatch.setattr(agent_worker, "LOCK_RENEW_INTERVAL_SECONDS", 0.01)
        entry_id, fields = _entry(request_id="r-lost")

        await _process(client, entry_id, fields)

        events = [e["type"] for e in _published(client, "r-lost")]
        assert events == ["token", "done"]
        assert _count(metrics.agent_thread_lock_lost_total) == lost_before + 1, "once: a lock that is lost is not asked about again"

    async def test_a_redis_error_while_renewing_does_not_end_the_turn(self, monkeypatch):
        class _Flaky(FakeRedis):
            async def eval(self, script, numkeys, *keys_and_args):
                if script == streams._RENEW_LOCK_SCRIPT and not self.renewals:
                    self.renewals.append(("blip", 0))
                    raise ConnectionError("redis blip")
                return await super().eval(script, numkeys, *keys_and_args)

        client = _Flaky()

        async def turn(text, thread_id, ctx, **kwargs):
            async with asyncio.timeout(10):  # until it renewed, not for a fixed time: a busy machine fits one renewal in 60 ms
                while len(client.renewals) < 3:
                    await asyncio.sleep(0.01)
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        monkeypatch.setattr(agent_worker, "LOCK_RENEW_INTERVAL_SECONDS", 0.01)
        entry_id, fields = _entry(request_id="r-blip")

        await _process(client, entry_id, fields)

        assert [e["type"] for e in _published(client, "r-blip")] == ["done"]
        assert len(client.renewals) >= 3, "kept renewing after the failed one"


class TestSameThreadJobsAreSerialized:
    """process_request's per-thread lock (streams.py::acquire_thread_lock) —
    the fix for the checkpoint-fork race two jobs on the SAME thread_id
    used to be able to hit (see agent_worker.py's own module docstring):
    both would read the checkpointer's latest state as their parent and
    both write a child from it, silently corrupting whichever one lost.
    Distinct from TestConcurrentDispatch above, which proves DIFFERENT
    thread_ids genuinely overlap — this proves the SAME thread_id does
    NOT, by design."""

    async def test_a_second_turn_on_the_same_thread_is_rejected_fast_not_queued(self, monkeypatch):
        handler_started = asyncio.Event()
        release_handler = asyncio.Event()
        calls = []

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            calls.append(1)
            handler_started.set()
            await release_handler.wait()
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id_1, fields_1 = _entry(request_id="r1", thread_id="same-thread")
        entry_id_2, fields_2 = _entry(request_id="r2", thread_id="same-thread")

        first = asyncio.create_task(_process(client, entry_id_1, fields_1))
        await handler_started.wait()  # first job now genuinely holds the lock
        await _process(client, entry_id_2, fields_2)  # second, while first is still in flight
        release_handler.set()
        await first

        # The second job never even reached the graph — rejected before
        # calling astream_events_turn at all.
        assert calls == [1]
        r2_events = _published(client, "r2")
        assert len(r2_events) == 1
        assert r2_events[0]["type"] == "error"
        assert r2_events[0]["code"] == "thread_busy"
        # Still acked — a rejected job must not be redelivered either.
        assert entry_id_2 in client.acked
        r1_events = _published(client, "r1")
        assert r1_events == [{"type": "done"}]

    async def test_lock_releases_at_the_terminal_event_not_after_trailing_cleanup(self, monkeypatch):
        """Regression guard for the real bug found in
        tests/integration/test_worker_scaling.py's real-subprocess HITL
        test: the FIRST version of this fix released the lock in
        process_request's own outer `finally` (after `handler()` fully
        returned), which still left a window between "terminal event
        published, client can already act on it" and "lock actually
        freed" — wide enough that ~1/3 of a real 40-way concurrent
        pause/resume load got spuriously rejected as THREAD_BUSY. The fix
        releases the lock the INSTANT the handler publishes a terminal
        event, before the underlying astream_events_turn generator's own
        trailing cleanup (Langfuse trace close, budget-release bookkeeping)
        even runs. Proven here by making that trailing cleanup slow and
        observable: a second job on the same thread must succeed WHILE
        it's still in progress, not after."""
        trailing_cleanup_started = asyncio.Event()
        release_trailing_cleanup = asyncio.Event()
        calls = 0

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            # Only the FIRST call (r1) does the slow trailing-cleanup
            # dance — r2 reuses this same monkeypatched function (both
            # jobs target the same thread_id), and must complete
            # immediately so this test can prove IT succeeded while r1's
            # own cleanup was still in progress, not get dragged into it.
            nonlocal calls
            calls += 1
            is_first_call = calls == 1
            yield {"type": "done"}
            if is_first_call:
                # Simulates astream_events_turn's own post-yield cleanup
                # (runtime/stream.py's fire-and-forget budget-release task
                # creation, closing the Langfuse trace) — genuinely slow
                # here so a premature-release regression would show up
                # directly.
                trailing_cleanup_started.set()
                await release_trailing_cleanup.wait()

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id_1, fields_1 = _entry(request_id="r1", thread_id="same-thread")
        entry_id_2, fields_2 = _entry(request_id="r2", thread_id="same-thread")

        first = asyncio.create_task(_process(client, entry_id_1, fields_1))
        await trailing_cleanup_started.wait()  # "done" already published; first job's own cleanup still running
        await _process(client, entry_id_2, fields_2)
        release_trailing_cleanup.set()
        await first

        r2_events = _published(client, "r2")
        assert r2_events == [{"type": "done"}], (
            "the second job was rejected while the first was still in its own "
            "trailing cleanup — the lock was released too late"
        )

    async def test_a_turn_and_a_resume_on_the_same_thread_also_exclude_each_other(self, monkeypatch):
        """The lock is keyed by thread_id, not by job kind — a resume
        racing a fresh turn on the same thread_id is exactly the "double
        texting onto a paused thread" scenario runtime/stream.py's own
        PENDING_APPROVAL handling already guards at the graph level; this
        proves the dispatcher-level lock backs it up too."""
        handler_started = asyncio.Event()
        release_handler = asyncio.Event()

        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            handler_started.set()
            await release_handler.wait()
            yield {"type": "done"}

        async def fake_resume(thread_id, *, approved, ctx):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        monkeypatch.setattr(agent_worker, "astream_events_resume", fake_resume)
        client = FakeRedis()
        entry_id_1, fields_1 = _entry(kind="turn", request_id="r1", thread_id="same-thread")
        entry_id_2, fields_2 = _entry(kind="resume", request_id="r2", thread_id="same-thread")

        turn_task = asyncio.create_task(_process(client, entry_id_1, fields_1))
        await handler_started.wait()
        await _process(client, entry_id_2, fields_2)
        release_handler.set()
        await turn_task

        r2_events = _published(client, "r2")
        assert r2_events[0]["code"] == "thread_busy"

    async def test_a_third_job_proceeds_normally_once_the_lock_is_released(self, monkeypatch):
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id_1, fields_1 = _entry(request_id="r1", thread_id="same-thread")
        entry_id_2, fields_2 = _entry(request_id="r2", thread_id="same-thread")

        await _process(client, entry_id_1, fields_1)  # runs and releases
        await _process(client, entry_id_2, fields_2)  # lock is free again

        r2_events = _published(client, "r2")
        assert r2_events == [{"type": "done"}]

    async def test_different_thread_ids_never_contend(self, monkeypatch):
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        client = FakeRedis()
        entry_id_1, fields_1 = _entry(request_id="r1", thread_id="thread-a")
        entry_id_2, fields_2 = _entry(request_id="r2", thread_id="thread-b")

        await asyncio.gather(
            _process(client, entry_id_1, fields_1),
            _process(client, entry_id_2, fields_2),
        )

        for rid in ("r1", "r2"):
            events = _published(client, rid)
            assert events == [{"type": "done"}]


class FakeGraph:
    """Stands in for the real compiled graph's `aget_state` — just enough to drive `_classify_reclaimed_turn`
    without a real checkpointer/Postgres.
    """

    def __init__(self, states: dict | None = None, paused: set | None = None, drained: set | None = None):
        self._states = states or {}
        self._paused = paused or set()
        self._drained = drained or set()

    async def aget_state(self, config):
        thread_id = config["configurable"]["thread_id"]
        messages = self._states.get(thread_id, [])
        if thread_id in self._paused:
            task = SimpleNamespace(interrupts=[SimpleNamespace(value={"tool_calls": []})])
            return SimpleNamespace(
                values={"messages": messages}, next=("human_approval",), tasks=[task]
            )
        # A turn that stopped mid-flight has a node still to run; `drained` marks a thread whose
        # graph has nothing pending (a finished turn, or a checkpoint whose pending node is gone).
        pending = () if thread_id in self._drained else ("agent",)
        return SimpleNamespace(values={"messages": messages}, next=pending, tasks=[])


class RaisingGraph:
    async def aget_state(self, config):
        raise RuntimeError("checkpoint deserialization failed")


class TestClassifyReclaimedTurn:
    """`_classify_reclaimed_turn` is the safety check standing between "a
    crashed worker's turn" and "silently running it again" — see this
    module's own docstring for the three outcomes and why a mutating/
    outward tool call already having run no longer makes it unsafe (it
    just means retry via CONTINUATION, `"retry_continue"`, rather than a
    fresh restart)."""

    async def test_a_crash_while_a_retry_is_in_progress_is_continued_from_the_turns_own_question(self):
        """`retry_output` writes a tagged AIMessage (the rejected answer) and a tagged HumanMessage (the feedback).
        Neither is the person's turn, and neither means the turn finished."""
        graph = FakeGraph({"t1": [
            HumanMessage(content="what is the refund policy", id="q"),
            AIMessage(content="I am not sure.", id="a", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
            HumanMessage(content="cite your sources", id="f", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
        ]})
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_a_rejected_answer_is_not_a_finished_turn(self):
        """The state `retry_output` never leaves a checkpoint in today (it writes the answer's tag and the feedback together),
        but the question 'is this a final answer' must not depend on that: a tagged answer is the one about to be replaced."""
        graph = FakeGraph({"t1": [
            HumanMessage(content="what is the refund policy", id="q"),
            AIMessage(content="I am not sure.", id="a", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
        ]})
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_a_turn_that_finished_after_a_retry_is_dead_lettered(self):
        graph = FakeGraph({"t1": [
            HumanMessage(content="what is the refund policy", id="q"),
            AIMessage(content="I am not sure.", id="a", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
            HumanMessage(content="cite your sources", id="f", additional_kwargs={RETRY_ARTIFACT_KEY: True}),
            AIMessage(content="Refunds are available for thirty days [1].", id="b"),
        ]})
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "dead_letter"

    async def test_an_unfinished_turn_with_nothing_left_to_run_is_dead_lettered_not_continued(self):
        """Continuing it would run nothing and end the turn with no answer. This is what a checkpoint whose pending
        node this build no longer recognises looks like (a renamed router hides it)."""
        before = _count(metrics.agent_checkpoint_issue_total, reason="nothing_to_continue")
        graph = FakeGraph(
            {"t1": [HumanMessage(content="what is my balance", id="q")]},
            drained={"t1"},
        )

        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "dead_letter"
        assert _count(metrics.agent_checkpoint_issue_total, reason="nothing_to_continue") == before + 1

    async def test_no_checkpoint_at_all_is_retried_fresh(self):
        graph = FakeGraph()  # thread never seen -> empty state
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_fresh"

    async def test_a_human_message_with_nothing_after_it_is_continued(self):
        graph = FakeGraph({"t1": [HumanMessage(content="hi")]})
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_a_completed_read_only_tool_call_is_continued(self):
        graph = FakeGraph(
            {"t1": [HumanMessage(content="hi"), ToolMessage(content="42", name="calculator", tool_call_id="c1")]}
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_a_completed_mutating_tool_call_is_continued_not_dead_lettered(self):
        """The core fix: a turn that already ran a mutating tool used to
        be judged unsafe outright and dead-lettered. It's now judged
        SAFE-VIA-CONTINUATION instead — `astream_events_continue_turn`
        never re-asks the LLM, so the already-completed tool call is never
        re-executed regardless of what it was."""
        graph = FakeGraph(
            {"t1": [HumanMessage(content="add a note"), ToolMessage(content="ok", name="add_note", tool_call_id="c1")]}
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_only_looks_after_the_most_recent_human_message(self):
        """A tool call from an EARLIER, already-completed turn on this
        same thread must not poison the classification for a later,
        still-fresh turn that hasn't touched any tool yet."""
        graph = FakeGraph(
            {
                "t1": [
                    HumanMessage(content="add a note"),
                    ToolMessage(content="ok", name="add_note", tool_call_id="c1"),
                    AIMessage(content="Done."),
                    HumanMessage(content="what's the weather"),  # this turn's own message
                ]
            }
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_an_unreadable_checkpoint_is_dead_lettered(self):
        assert await agent_worker._classify_reclaimed_turn(RaisingGraph(), "t1") == "dead_letter"

    async def test_a_turn_that_already_produced_a_final_answer_is_dead_lettered(self):
        """Closes a real, narrower gap: a plain Q&A turn with NO tool
        calls at all that fully finished (usage already recorded via
        _record_turn_metrics) but crashed before this job's own ack would
        otherwise be judged retryable and blindly re-run — wasting a
        second LLM call and double-recording that turn's usage cost for no
        benefit. Nothing to CONTINUE either (state.next is empty), so
        dead-letter, not retry_continue, is the only sound outcome."""
        graph = FakeGraph(
            {"t1": [HumanMessage(content="what's 2+2?"), AIMessage(content="4")]}
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "dead_letter"

    async def test_a_turn_still_holding_pending_tool_calls_is_continued(self):
        """An AIMessage that itself REQUESTS tool calls (not yet executed
        — no ToolMessage exists for it) means the crash happened before
        the tools even ran, not after the turn finished — must not be
        confused with a genuinely completed final answer."""
        graph = FakeGraph(
            {
                "t1": [
                    HumanMessage(content="add a note about X"),
                    AIMessage(content="", tool_calls=[{"name": "add_note", "args": {}, "id": "c1"}]),
                ]
            }
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "retry_continue"

    async def test_a_turn_paused_at_a_real_interrupt_is_dead_lettered(self):
        """A "turn" job only ever reaches this function if it was reclaimed (its worker died before
        process_request's own ack), and a healthy worker acks a job that reaches a pause the same as one that
        finishes — so finding a real human_approval interrupt here means the crash landed in the narrow sliver
        strictly AFTER it fired.
        """
        graph = FakeGraph(
            {"t1": [HumanMessage(content="do the risky thing")]}, paused={"t1"}
        )
        assert await agent_worker._classify_reclaimed_turn(graph, "t1") == "dead_letter"


class TestHandleReclaimedJob:
    """`_handle_reclaimed_job` is what `_reclaim_loop` calls for every entry `streams.py::reclaim_stale_entries`
    finds abandoned by a dead worker — see this module's own docstring for the full per-kind policy.
    """

    async def test_a_turn_that_never_ran_a_tool_is_retried_fresh(self):
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn", request_id="r1", thread_id="t1")
        before_retried = _count(agent_worker.metrics.agent_worker_job_reclaimed_total, queue="agent", outcome="retried")

        await _reclaim(client, entry_id, fields, graph=FakeGraph())

        # No error surfaced, nothing dead-lettered — the caller listening on
        # r1's results stream stays blocked, transparently waiting for the
        # retry's own real outcome instead.
        assert results_stream_key("r1") not in client.streams
        assert dead_letter_stream_key(REQUESTS_STREAM) not in client.streams
        assert client.acked == [entry_id]

        republished = client.streams[REQUESTS_STREAM]
        assert len(republished) == 1
        new_payload = json.loads(republished[0][1]["payload"])
        assert new_payload["request_id"] == "r1"
        assert new_payload["kind"] == "turn"  # thread never checkpointed anything -> fresh restart, not continue
        assert new_payload["_reclaim_attempts"] == 1
        assert (
            _count(agent_worker.metrics.agent_worker_job_reclaimed_total, queue="agent", outcome="retried")
            == before_retried + 1
        )

    async def test_a_turn_that_already_ran_a_mutating_tool_is_retried_via_continue(self):
        """The core fix: this used to be dead-lettered outright. It's now
        republished as `"turn_continue"` (`astream_events_continue_turn`)
        instead — safe because that continues the exact checkpointed run
        rather than re-asking the LLM from scratch, so the already-run
        mutating tool call is never re-executed."""
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn", request_id="r2", thread_id="t2")
        graph = FakeGraph(
            {"t2": [HumanMessage(content="hi"), ToolMessage(content="ok", name="add_note", tool_call_id="c1")]}
        )

        await _reclaim(client, entry_id, fields, graph=graph)

        assert results_stream_key("r2") not in client.streams  # no error surfaced — the retry's own outcome will publish it
        assert dead_letter_stream_key(REQUESTS_STREAM) not in client.streams
        assert client.acked == [entry_id]
        republished = client.streams[REQUESTS_STREAM]
        assert len(republished) == 1
        new_payload = json.loads(republished[0][1]["payload"])
        assert new_payload["request_id"] == "r2"
        assert new_payload["kind"] == "turn_continue"

    async def test_a_turn_that_already_finished_is_dead_lettered_not_retried(self):
        """The one "turn" case still dead-lettered unconditionally: nothing
        left to continue (state.next is empty), and restarting fresh would
        double-record this turn's already-recorded usage/cost."""
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn", request_id="r2b", thread_id="t2b")
        graph = FakeGraph({"t2b": [HumanMessage(content="2+2?"), AIMessage(content="4")]})

        await _reclaim(client, entry_id, fields, graph=graph)

        events = _published(client, "r2b")
        assert events[0]["code"] == "worker_lost"
        dead = client.streams[dead_letter_stream_key(REQUESTS_STREAM)]
        assert len(dead) == 1
        assert client.acked == [entry_id]
        assert REQUESTS_STREAM not in client.streams or all(
            json.loads(f["payload"]).get("request_id") != "r2b"
            for _, f in client.streams.get(REQUESTS_STREAM, [])
        )  # never republished

    async def test_a_turn_already_at_the_retry_cap_is_dead_lettered_even_though_safe(self, monkeypatch):
        """A "poison pill" job that keeps crashing whichever worker picks
        it up must eventually land in the dead letter stream for a human,
        not loop crash/reclaim/retry forever."""
        monkeypatch.setattr(agent_worker, "MAX_AUTO_RECLAIM_RETRIES", 1)
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn", request_id="r3", thread_id="t3")
        payload = json.loads(fields["payload"])
        payload["_reclaim_attempts"] = 1  # already retried once
        fields = {"payload": json.dumps(payload)}

        await _reclaim(client, entry_id, fields, graph=FakeGraph())

        events = _published(client, "r3")
        assert events[0]["code"] == "worker_lost"
        assert len(client.streams[dead_letter_stream_key(REQUESTS_STREAM)]) == 1

    async def test_a_resume_is_always_auto_retried_now_that_tools_are_idempotent(self):
        """Unlike "turn", "resume" needs no checkpoint inspection at all — it continues an EXISTING checkpoint's
        already-pending tool_calls under their own original tool_call_ids, and every mutating/outward tool now
        dedupes on that id (app/core/tool_idempotency.py), so re-invoking one that already completed just
        returns its cached result instead of running again.
        """
        client = FakeRedis()
        entry_id, fields = _entry(kind="resume", request_id="r4", thread_id="t4")

        await _reclaim(client, entry_id, fields, graph=FakeGraph())

        assert results_stream_key("r4") not in client.streams
        assert dead_letter_stream_key(REQUESTS_STREAM) not in client.streams
        assert client.acked == [entry_id]
        republished = client.streams[REQUESTS_STREAM]
        assert json.loads(republished[0][1]["payload"])["kind"] == "resume"

    async def test_a_cancel_is_always_auto_retried(self):
        """Cancelling is inherently idempotent — safe regardless of
        checkpoint state, no inspection needed at all."""
        client = FakeRedis()
        entry_id, fields = _entry(kind="cancel", request_id="r5", thread_id="t5")

        await _reclaim(client, entry_id, fields, graph=FakeGraph())

        assert results_stream_key("r5") not in client.streams
        assert dead_letter_stream_key(REQUESTS_STREAM) not in client.streams
        assert client.acked == [entry_id]
        republished = client.streams[REQUESTS_STREAM]
        assert json.loads(republished[0][1]["payload"])["kind"] == "cancel"

    async def test_an_unreadable_payload_still_acks_and_dead_letters_without_raising(self):
        client = FakeRedis()
        entry_id = "9-0"
        fields = {"payload": "not valid json"}

        await _reclaim(client, entry_id, fields, graph=FakeGraph())  # must not raise

        assert client.acked == [entry_id]
        dead = client.streams[dead_letter_stream_key(REQUESTS_STREAM)]
        assert len(dead) == 1


class TestReclaimLoop:
    async def test_reclaims_a_dead_lettered_kind_end_to_end_then_stops_when_signalled(self, monkeypatch):
        """A "turn" that already finished is used here specifically because
        it's the one "turn" case still dead-lettered unconditionally
        (nothing left to continue, and restarting fresh would double-bill
        it — see this module's own docstring) — proves the loop's own
        wiring (reclaim -> handle -> stop) without needing a separate
        scenario."""
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        entry_id, fields = _entry(kind="turn", request_id="r5", thread_id="t5")
        client.streams[REQUESTS_STREAM] = [(entry_id, fields)]
        client._delivered[entry_id] = 999_999_999  # already long abandoned
        graph = FakeGraph({"t5": [HumanMessage(content="hi"), AIMessage(content="done")]})

        stop_event = asyncio.Event()
        task = asyncio.create_task(agent_worker._reclaim_loop(client, stop_event, graphs={"ecorp": graph}))
        await asyncio.sleep(0.05)  # let at least one pass run
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        events = _published(client, "r5")
        assert events[0]["code"] == "worker_lost"
        assert entry_id in client.acked

    async def test_reclaims_a_turn_via_continue_end_to_end(self, monkeypatch):
        """A "turn" that already ran a mutating tool call, reclaimed
        end-to-end, must come out republished as `"turn_continue"` — not
        dead-lettered (the old behavior) and not a plain `"turn"` restart
        (which would mint new tool_call_ids and risk re-running that call)."""
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        _, fields = _entry(kind="turn", request_id="r6", thread_id="t6")
        # Via xadd + xreadgroup (not a direct `client.streams[...] = ...`
        # splice like the sibling test above) so the entry gets a REAL,
        # distinct id from FakeRedis's own counter — needed here because
        # this test's own retry republishes a second entry onto the same
        # stream, and a collision with `entry_id` would make the two
        # indistinguishable.
        entry_id = await client.xadd(REQUESTS_STREAM, fields)
        await client.xreadgroup("some-other-group", "dead-consumer", {REQUESTS_STREAM: ">"})
        client._delivered[entry_id] = 999_999_999
        graph = FakeGraph(
            {"t6": [HumanMessage(content="hi"), ToolMessage(content="ok", name="add_note", tool_call_id="c1")]}
        )

        stop_event = asyncio.Event()
        task = asyncio.create_task(agent_worker._reclaim_loop(client, stop_event, graphs={"ecorp": graph}))
        await asyncio.sleep(0.05)
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert entry_id in client.acked
        assert results_stream_key("r6") not in client.streams  # no error surfaced
        republished = [
            f for eid, f in client.streams[REQUESTS_STREAM] if eid != entry_id
        ]
        assert len(republished) == 1
        republished_payload = json.loads(republished[0]["payload"])
        assert republished_payload["request_id"] == "r6"
        assert republished_payload["kind"] == "turn_continue"

    async def test_a_redis_error_during_a_pass_does_not_kill_the_loop(self, monkeypatch):
        """One bad reclaim pass (a transient Redis blip) must not end
        reclaim coverage for this whole worker process's life — the next
        interval should still run."""
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        calls = []

        async def flaky_reclaim(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("redis blip")
            return []

        monkeypatch.setattr(agent_worker, "reclaim_stale_entries", flaky_reclaim)

        stop_event = asyncio.Event()
        task = asyncio.create_task(agent_worker._reclaim_loop(client, stop_event, graphs={"ecorp": FakeGraph()}))
        # Wait for the behaviour, not for a fixed time: 50 ms of wall clock was enough on an idle machine and failed once in a full run on a loaded one.
        clock = asyncio.get_running_loop().time
        deadline = clock() + 2
        while len(calls) < 2 and clock() < deadline:
            await asyncio.sleep(0.005)
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert len(calls) >= 2  # survived the first pass's failure and ran again


async def _noop_async(*args, **kwargs):
    return None


class TestParseWorkerDomains:
    KNOWN = ["ecorp", "ops", "sales", "support"]

    def test_a_single_name(self):
        assert agent_worker.parse_worker_domains("support", self.KNOWN) == ("support",)

    def test_a_list_keeps_the_order_given_ignores_spaces_and_drops_repeats(self):
        assert agent_worker.parse_worker_domains(" sales, ecorp ,sales,", self.KNOWN) == ("sales", "ecorp")

    def test_all_is_every_registered_domain(self):
        assert agent_worker.parse_worker_domains("all", self.KNOWN) == tuple(self.KNOWN)

    def test_a_typo_fails_loud_and_names_what_is_valid(self):
        with pytest.raises(ValueError, match=r"'suport'.*ecorp, ops, sales, support"):
            agent_worker.parse_worker_domains("ecorp,suport", self.KNOWN)

    @pytest.mark.parametrize("spec", ["", " , "])
    def test_naming_no_domain_fails_instead_of_serving_nothing(self, spec):
        with pytest.raises(ValueError, match="empty"):
            agent_worker.parse_worker_domains(spec, self.KNOWN)


def test_one_read_budget_is_split_across_the_streams_but_never_below_one(monkeypatch):
    """XREADGROUP's COUNT is per stream: handing the whole budget to each would claim domains x concurrency."""
    monkeypatch.setattr(agent_worker, "_READ_COUNT", 10)
    assert agent_worker._read_count_per_stream(1) == 10
    assert agent_worker._read_count_per_stream(4) == 2
    assert agent_worker._read_count_per_stream(25) == 1


class TestEachJobRunsOnItsOwnDomain:
    @pytest.fixture
    def seen(self, monkeypatch):
        """Every graph-running entry point records the domain bound when it ran."""
        seen = []

        async def turn(text, thread_id, ctx, **kwargs):
            seen.append(current_domain())
            yield {"type": "done"}

        async def resume(thread_id, approved, ctx, **kwargs):
            seen.append(current_domain())
            yield {"type": "done"}

        async def continue_turn(thread_id, ctx, **kwargs):
            seen.append(current_domain())
            yield {"type": "done"}

        async def cancel(thread_id, ctx):
            seen.append(current_domain())
            return True

        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        monkeypatch.setattr(agent_worker, "astream_events_resume", resume)
        monkeypatch.setattr(agent_worker, "astream_events_continue_turn", continue_turn)
        monkeypatch.setattr(agent_worker, "cancel_run", cancel)
        return seen

    @pytest.mark.parametrize("kind", ["turn", "turn_continue", "resume", "cancel"])
    async def test_every_kind_runs_on_the_graph_of_the_stream_it_came_from(self, seen, kind):
        entry_id, fields = _entry(kind=kind)

        await agent_worker.process_request(FakeRedis(), entry_id, fields, domain="support")

        assert seen == ["support"]
        assert current_domain() == "ecorp"  # and the binding does not outlive the job

    async def test_the_ack_goes_to_the_stream_the_job_was_read_from(self, seen):
        client = FakeRedis()
        entry_id, fields = _entry()

        await agent_worker.process_request(client, entry_id, fields, domain="ops")

        assert client.ack_calls == [(requests_stream_key("ops"), entry_id)]

    async def test_the_ack_still_goes_to_that_stream_when_the_job_fails(self, monkeypatch):
        async def boom(*args, **kwargs):
            raise RuntimeError("graph exploded")
            yield  # pragma: no cover - makes this an async generator

        monkeypatch.setattr(agent_worker, "astream_events_turn", boom)
        client = FakeRedis()
        entry_id, fields = _entry()

        await agent_worker.process_request(client, entry_id, fields, domain="sales")

        assert client.ack_calls == [(requests_stream_key("sales"), entry_id)]

    async def test_jobs_in_flight_together_do_not_see_each_others_domain(self, monkeypatch):
        """The jobs of different domains overlap in one process: each task keeps its own binding."""
        release = asyncio.Event()
        seen = {}

        async def turn(text, thread_id, ctx, **kwargs):
            await release.wait()  # every job is inside its handler before any finishes
            seen[thread_id] = current_domain()
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        client = FakeRedis()
        jobs = [
            asyncio.create_task(
                agent_worker.process_request(client, *_entry(request_id=f"r-{d}", thread_id=f"t-{d}"), domain=d)
            )
            for d in ("ecorp", "support", "ops", "sales")
        ]
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(*jobs)

        assert seen == {"t-ecorp": "ecorp", "t-support": "support", "t-ops": "ops", "t-sales": "sales"}


class _BlockingFakeRedis(FakeRedis):
    """`xreadgroup` yields when idle (the real one blocks), so `run()`'s loop cannot starve the event loop; it also records its calls."""

    def __init__(self):
        super().__init__()
        self.reads = []

    async def aclose(self):
        pass

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        self.reads.append((list(streams), count))
        result = await super().xreadgroup(group, consumer, streams, count=count, block=block)
        if not result:
            await asyncio.sleep(0.01)
        return result


class TestRunServesEveryConfiguredDomain:
    async def test_one_process_reads_each_domains_stream_and_runs_each_job_on_its_graph(self, monkeypatch):
        seen = {}

        async def turn(text, thread_id, ctx, **kwargs):
            seen[thread_id] = current_domain()
            yield {"type": "done"}

        built = []

        async def init_graph(domain=None):
            built.append(domain)
            return f"graph-{domain}"

        async def no_reclaim(*args, **kwargs):
            return None

        client = _BlockingFakeRedis()
        support_id = await client.xadd(requests_stream_key("support"), _entry(request_id="r-s", thread_id="t-s")[1])
        ops_id = await client.xadd(requests_stream_key("ops"), _entry(request_id="r-o", thread_id="t-o")[1])
        monkeypatch.setattr(agent_worker, "AGENT_WORKER_DOMAINS", "support, ops")
        monkeypatch.setattr(agent_worker, "astream_events_turn", turn)
        monkeypatch.setattr(agent_worker, "init_graph_async", init_graph)
        monkeypatch.setattr(agent_worker, "get_client", lambda: client)
        monkeypatch.setattr(agent_worker, "_reclaim_loop", no_reclaim)
        monkeypatch.setattr(agent_worker, "close_adapters", AsyncMock())
        monkeypatch.setattr(agent_worker.sql_store, "close_pool", AsyncMock())
        monkeypatch.setattr(agent_worker, "close_checkpointer_pool", AsyncMock())

        async def stop_once_both_are_acked():
            while len(client.acked) < 2:
                await asyncio.sleep(0.01)
            os.kill(os.getpid(), signal.SIGTERM)

        stopper = asyncio.create_task(stop_once_both_are_acked())
        await asyncio.wait_for(agent_worker.run(), 30)
        await stopper

        assert built == ["support", "ops"]  # every graph built at boot, none for a domain it does not serve
        assert set(client.groups) == {requests_stream_key("support"), requests_stream_key("ops")}
        assert client.reads[0][0] == [requests_stream_key("support"), requests_stream_key("ops")]  # one call, both streams
        assert seen == {"t-s": "support", "t-o": "ops"}
        assert sorted(client.ack_calls) == sorted(
            [(requests_stream_key("support"), support_id), (requests_stream_key("ops"), ops_id)]
        )

    async def test_a_typo_in_the_domain_list_stops_the_process_before_it_reads_anything(self, monkeypatch):
        client = _BlockingFakeRedis()
        monkeypatch.setattr(agent_worker, "AGENT_WORKER_DOMAINS", "ecorp,suport")
        monkeypatch.setattr(agent_worker, "get_client", lambda: client)

        with pytest.raises(ValueError, match="suport"):
            await agent_worker.run()

        assert client.reads == []


class _RunHarness:
    """Runs `agent_worker.run()` against a `_BlockingFakeRedis` with everything outside the read loop stubbed out."""

    def __init__(self, monkeypatch, client, turn=None):
        self.client = client

        async def default_turn(text, thread_id, ctx, **kwargs):
            yield {"type": "done"}

        async def init_graph(domain=None):
            return f"graph-{domain}"

        async def no_reclaim(*args, **kwargs):
            return None

        monkeypatch.setattr(agent_worker, "AGENT_WORKER_DOMAINS", "ecorp")
        monkeypatch.setattr(agent_worker, "astream_events_turn", turn or default_turn)
        monkeypatch.setattr(agent_worker, "init_graph_async", init_graph)
        monkeypatch.setattr(agent_worker, "get_client", lambda: client)
        monkeypatch.setattr(agent_worker, "_reclaim_loop", no_reclaim)
        monkeypatch.setattr(agent_worker, "close_adapters", AsyncMock())
        monkeypatch.setattr(agent_worker.sql_store, "close_pool", AsyncMock())
        monkeypatch.setattr(agent_worker, "close_checkpointer_pool", AsyncMock())

    async def until(self, condition, timeout=5.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not condition():
            assert asyncio.get_running_loop().time() < deadline, "timed out waiting for the worker"
            await asyncio.sleep(0.005)

    async def run_until(self, condition):
        worker = asyncio.create_task(agent_worker.run())
        try:
            await self.until(condition)
        finally:
            os.kill(os.getpid(), signal.SIGTERM)
            await asyncio.wait_for(worker, 10)


class TestAWorkerReadsOnlyWhatItCanStart:
    async def test_a_worker_with_no_free_slot_does_not_read_from_the_queue(self, monkeypatch):
        """It used to claim up to its whole concurrency at once and wait on the semaphore for each entry: the claimed entry's idle clock ran while it
        waited, so under saturation 'idle' measured the queue, and a healthy job was reclaimed and run a second time (PRODUCTION_REVIEW.md R05)."""
        monkeypatch.setattr(agent_worker, "_MAX_CONCURRENCY", 1)
        monkeypatch.setattr(agent_worker, "_BLOCK_MS", 20)
        first_may_finish = asyncio.Event()
        started = []

        async def turn(text, thread_id, ctx, **kwargs):
            started.append(thread_id)
            if thread_id == "t-first":
                await first_may_finish.wait()
            yield {"type": "done"}

        client = _BlockingFakeRedis()
        first = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-first", thread_id="t-first")[1])
        second = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-second", thread_id="t-second")[1])
        harness = _RunHarness(monkeypatch, client, turn)

        worker = asyncio.create_task(agent_worker.run())
        await harness.until(lambda: started == ["t-first"])
        await asyncio.sleep(0.15)  # several block periods with the only slot busy
        reads_while_saturated = len(client.reads)
        await asyncio.sleep(0.1)

        assert second not in client._delivered, "claimed while no slot was free to start it"
        assert len(client.reads) == reads_while_saturated, "no read at all while saturated"

        first_may_finish.set()
        await harness.until(lambda: {first, second} <= set(client.acked))
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)
        assert started == ["t-first", "t-second"]

    async def test_the_read_asks_for_no_more_entries_than_there_are_free_slots(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "_MAX_CONCURRENCY", 3)
        monkeypatch.setattr(agent_worker, "_BLOCK_MS", 20)
        release = asyncio.Event()

        async def turn(text, thread_id, ctx, **kwargs):
            await release.wait()
            yield {"type": "done"}

        client = _BlockingFakeRedis()
        await client.xadd(REQUESTS_STREAM, _entry(request_id="r1", thread_id="t1")[1])
        harness = _RunHarness(monkeypatch, client, turn)

        async def after_the_second_read():
            await harness.until(lambda: len(client.reads) >= 2)
            release.set()

        asker = asyncio.create_task(after_the_second_read())
        await harness.run_until(lambda: len(client.acked) == 1)
        await asker

        assert [count for _streams, count in client.reads[:2]] == [3, 2], "all three free, then two once one is busy"

    async def test_slots_a_read_did_not_use_are_given_back(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "_MAX_CONCURRENCY", 2)
        client = _BlockingFakeRedis()
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: len(client.reads) >= 6)

        assert {count for _streams, count in client.reads} == {2}, "an empty read leaked a slot, so the next one could ask for fewer"

    async def test_a_worker_told_to_stop_while_every_slot_is_busy_is_not_held_up_by_the_wait_for_a_slot(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "_MAX_CONCURRENCY", 1)
        monkeypatch.setattr(agent_worker, "_BLOCK_MS", 20)
        never = asyncio.Event()
        started = []

        async def turn(text, thread_id, ctx, **kwargs):
            started.append(thread_id)
            await never.wait()
            yield {"type": "done"}  # pragma: no cover

        client = _BlockingFakeRedis()
        await client.xadd(REQUESTS_STREAM, _entry(request_id="r1", thread_id="t1")[1])
        harness = _RunHarness(monkeypatch, client, turn)
        worker = asyncio.create_task(agent_worker.run())
        await harness.until(lambda: started == ["t1"])

        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.sleep(0.1)  # the loop is waiting for a slot that never comes; it must still notice

        assert not worker.done(), "the claimed job is still running, so the worker waits for it (graceful stop)"
        never.set()
        await asyncio.wait_for(worker, 10)


class TestTheWorkerProvesItIsAlive:
    """A worker whose event loop was stuck stayed 'up' with nothing to restart it: its loops leave a heartbeat the container's health check reads
    (app/platform/worker_heartbeat.py, PRODUCTION_REVIEW.md R22)."""

    async def test_the_read_loop_beats_on_every_pass(self, monkeypatch):
        beats = []
        monkeypatch.setattr(agent_worker, "beat", lambda queue, loop: beats.append((queue, loop)))
        client = _BlockingFakeRedis()
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: len(client.reads) >= 4)

        assert beats.count(("agent", "read")) >= 4

    async def test_a_worker_with_every_slot_busy_still_beats_because_it_is_waiting_not_hung(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "_MAX_CONCURRENCY", 1)
        monkeypatch.setattr(agent_worker, "_BLOCK_MS", 20)
        beats = []
        monkeypatch.setattr(agent_worker, "beat", lambda queue, loop: beats.append((queue, loop)))
        release = asyncio.Event()

        async def turn(text, thread_id, ctx, **kwargs):
            await release.wait()
            yield {"type": "done"}

        client = _BlockingFakeRedis()
        await client.xadd(REQUESTS_STREAM, _entry(request_id="r1", thread_id="t1")[1])
        harness = _RunHarness(monkeypatch, client, turn)
        worker = asyncio.create_task(agent_worker.run())
        await harness.until(lambda: len(client.reads) >= 1)
        saturated_from = len(beats)

        await asyncio.sleep(0.15)  # several block periods with the only slot busy

        assert len(beats) - saturated_from >= 3
        release.set()
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

    async def test_the_reclaim_loop_beats_each_time_it_wakes(self, monkeypatch):
        beats = []
        monkeypatch.setattr(agent_worker, "beat", lambda queue, loop: beats.append((queue, loop)))
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        stop = asyncio.Event()
        task = asyncio.create_task(agent_worker._reclaim_loop(FakeRedis(), stop, graphs={"ecorp": FakeGraph()}))

        await asyncio.sleep(0.08)
        stop.set()
        await asyncio.wait_for(task, 1)

        assert beats.count(("agent", "reclaim")) >= 3


class _FlakyReads(_BlockingFakeRedis):
    """The first `failures` reads raise what a dropped connection raises."""

    def __init__(self, failures=1, error=None):
        super().__init__()
        self.failures = failures
        self.error = error or redis_module.ConnectionError("Connection closed by server.")

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        if self.failures:
            self.failures -= 1
            raise self.error
        return await super().xreadgroup(group, consumer, streams, count=count, block=block)


class TestARedisBlipDoesNotEndTheWorker:
    """A Redis restart or a dropped connection raised out of `run()`, `asyncio.run` cancelled every turn in flight, the container restarted, and each of
    those turns waited out the reclaim idle (minutes) before it was continued (PRODUCTION_REVIEW.md R07, pattern 43)."""

    async def test_a_redis_error_while_reading_the_queue_is_survived_and_counted(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        before = _count(metrics.agent_worker_queue_read_failed_total, queue="agent")
        client = _FlakyReads(failures=2)
        entry_id = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-blip", thread_id="t-blip")[1])
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: entry_id in client.acked)

        assert [e["type"] for e in _published(client, "r-blip")] == ["done"]
        assert _count(metrics.agent_worker_queue_read_failed_total, queue="agent") == before + 2

    @pytest.mark.parametrize("error", [redis_module.TimeoutError("timed out"), ConnectionResetError("reset"), TimeoutError("socket")], ids=lambda e: type(e).__name__)
    async def test_a_timeout_or_a_socket_error_is_survived_the_same_way(self, monkeypatch, error):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        client = _FlakyReads(failures=1, error=error)
        entry_id = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-t", thread_id="t-t")[1])
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: entry_id in client.acked)

    async def test_a_command_redis_rejects_still_ends_the_process(self, monkeypatch):
        """Waiting does not fix a WRONGTYPE or a NOAUTH; hiding it behind a retry loop would make it silent."""
        client = _FlakyReads(failures=1, error=redis_module.ResponseError("WRONGTYPE"))
        _RunHarness(monkeypatch, client)

        with pytest.raises(redis_module.ResponseError):
            await asyncio.wait_for(agent_worker.run(), 5)

    async def test_a_worker_told_to_stop_during_the_backoff_ends_at_once(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 60.0)
        client = _FlakyReads(failures=10**6)
        harness = _RunHarness(monkeypatch, client)
        worker = asyncio.create_task(agent_worker.run())
        await harness.until(lambda: client.failures < 10**6)  # the first read failed: it is now in its 60 s backoff

        os.kill(os.getpid(), signal.SIGTERM)

        await asyncio.wait_for(worker, 5)

    async def test_the_backoff_starts_over_after_a_read_that_worked(self, monkeypatch):
        waits = []

        async def recorded_pause(stop_event, delay):
            waits.append(delay)
            return min(delay * 2, 5.0)

        monkeypatch.setattr(agent_worker, "pause_after_failed_read", recorded_pause)

        class _FailsTwiceThenReadsOnceThenFailsAgain(_FlakyReads):
            good_reads = 0

            async def xreadgroup(self, *a, **kw):
                if not self.failures:
                    self.good_reads += 1
                    if self.good_reads == 2:  # one read worked since the first two failures
                        self.failures = 1
                return await super().xreadgroup(*a, **kw)

        client = _FailsTwiceThenReadsOnceThenFailsAgain(failures=2)
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: len(waits) >= 3)

        assert waits[:3] == [agent_worker.READ_BACKOFF_START_SECONDS, agent_worker.READ_BACKOFF_START_SECONDS * 2, agent_worker.READ_BACKOFF_START_SECONDS]


class TestReclaimSweepsEveryDomain:
    async def test_each_domains_abandoned_job_is_judged_by_its_own_graph_and_goes_back_on_its_own_stream(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        asked = []

        class RecordingGraph(FakeGraph):
            def __init__(self, name):
                super().__init__({"t-x": [HumanMessage(content="hi")]})
                self.name = name

            async def aget_state(self, config):
                asked.append(self.name)
                return await super().aget_state(config)

        ids = {}
        for domain in ("support", "ops"):
            entry_id = await client.xadd(requests_stream_key(domain), _entry(request_id=f"r-{domain}", thread_id="t-x")[1])
            await client.xreadgroup("some-other-group", "dead-consumer", {requests_stream_key(domain): ">"})
            client._delivered[entry_id] = 999_999_999
            ids[domain] = entry_id
        graphs = {"support": RecordingGraph("support"), "ops": RecordingGraph("ops")}

        stop_event = asyncio.Event()
        task = asyncio.create_task(agent_worker._reclaim_loop(client, stop_event, graphs=graphs))
        await asyncio.sleep(0.05)
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert sorted(set(asked)) == ["ops", "support"]
        assert sorted(client.ack_calls) == sorted((requests_stream_key(d), ids[d]) for d in ("support", "ops"))
        for domain in ("support", "ops"):
            retried = [f for eid, f in client.streams[requests_stream_key(domain)] if eid != ids[domain]]
            assert [json.loads(f["payload"])["request_id"] for f in retried] == [f"r-{domain}"]

    async def test_a_failing_domain_does_not_stop_the_others_from_being_swept(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        swept = []

        async def reclaim(client, *, stream, **kwargs):
            swept.append(stream)
            if stream == requests_stream_key("support"):
                raise RuntimeError("redis blip")
            return []

        monkeypatch.setattr(agent_worker, "reclaim_stale_entries", reclaim)
        stop_event = asyncio.Event()
        graphs = {"support": FakeGraph(), "ops": FakeGraph()}
        task = asyncio.create_task(agent_worker._reclaim_loop(FakeRedis(), stop_event, graphs=graphs))
        await asyncio.sleep(0.05)
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert requests_stream_key("ops") in swept


class TestJobLogLines:
    async def test_every_line_of_a_job_carries_its_ids_and_the_job_is_timed(self, monkeypatch):
        async def fake_turn(text, thread_id, ctx, require_approval=False, read_only=False, autonomous=False, images=None, cancel_check=None):
            logging.getLogger("app.somewhere.deep").info("inside_the_turn")
            yield {"type": "done"}

        monkeypatch.setattr(agent_worker, "astream_events_turn", fake_turn)
        entry_id, fields = _entry(request_id="r1", thread_id="t1")

        with json_logs() as lines:
            await _process(FakeRedis(), entry_id, fields)

        by_message = {line["message"]: line for line in lines()}
        for message in ("agent_job_started", "inside_the_turn", "agent_job_finished"):
            line = by_message[message]
            assert (line["request_id"], line["thread_id"], line["tenant"], line["principal"], line["domain"]) == ("r1", "t1", "ecorp", "p1", "ecorp")
        assert by_message["agent_job_finished"]["duration_ms"] >= 0

    async def test_a_payload_with_no_usable_ctx_is_still_acked(self, monkeypatch):
        """The ids are read before the `try` that acks: a malformed payload must not raise there and be redelivered for ever."""
        client = FakeRedis()
        entry_id, fields = _entry(request_id="r1")
        fields["payload"] = json.dumps({"request_id": "r1", "kind": "turn", "ctx": "not-a-dict"})

        await _process(client, entry_id, fields)

        assert client.acked == [entry_id]


class _LosesItsGroup(_FlakyReads):
    """The consumer group is deleted under the worker once, as a flush or a Redis that restarted with no data does, and a read of a stream with no group raises what the
    server raises. `recreate_failures` of the attempts to make it again fail on the connection first."""

    def __init__(self, recreate_failures=0):
        super().__init__(failures=0)
        self.lost = False
        self.recreate_failures = recreate_failures
        self.created = []

    async def xgroup_create(self, stream, group, id="0", mkstream=False):
        if self.lost and self.recreate_failures:
            self.recreate_failures -= 1
            raise redis_module.ConnectionError("Connection closed by server.")
        self.created.append((stream, group, id))
        await super().xgroup_create(stream, group, id=id, mkstream=mkstream)

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        if not self.lost:
            self.lost = True
            self.groups.clear()
        for stream in streams:
            if group not in self.groups.get(stream, set()):
                raise redis_module.ResponseError(f"NOGROUP No such key '{stream}' or consumer group '{group}' in XREADGROUP with GROUP option")
        return await super().xreadgroup(group, consumer, streams, count=count, block=block)


class TestALostConsumerGroupIsMadeAgain:
    """A flush deleted the workers' stream and group; each worker's next `XREADGROUP` raised NOGROUP, which the read loop did not survive, and all of them exited:
    CI's `test-integration` waited for answers nobody would give until its time limit (docs/ENGINEERING_PATTERNS.md, pattern 43)."""

    async def test_the_worker_makes_its_group_again_counts_it_and_runs_the_job_that_waited(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        before = _count(metrics.agent_worker_queue_group_missing_total, queue="agent")
        client = _LosesItsGroup()
        entry_id = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-lost", thread_id="t-lost")[1])
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: entry_id in client.acked)

        assert [e["type"] for e in _published(client, "r-lost")] == ["done"]
        assert _count(metrics.agent_worker_queue_group_missing_total, queue="agent") == before + 1
        assert [(s, i) for s, _g, i in client.created] == [(REQUESTS_STREAM, "0")] * 2, "once at start, once after the loss, both from the start of the stream"

    async def test_a_failure_to_make_it_again_is_a_connection_problem_and_is_tried_again(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        client = _LosesItsGroup(recreate_failures=2)
        entry_id = await client.xadd(REQUESTS_STREAM, _entry(request_id="r-down", thread_id="t-down")[1])
        harness = _RunHarness(monkeypatch, client)

        await harness.run_until(lambda: entry_id in client.acked)

        assert client.recreate_failures == 0

    async def test_every_served_domains_group_is_made_again(self, monkeypatch):
        monkeypatch.setattr(agent_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        client = _LosesItsGroup()
        entry_id = await client.xadd(requests_stream_key("ops"), _entry(request_id="r-ops", thread_id="t-ops")[1])
        harness = _RunHarness(monkeypatch, client)
        monkeypatch.setattr(agent_worker, "AGENT_WORKER_DOMAINS", "support, ops")  # _RunHarness serves one domain by default

        await harness.run_until(lambda: entry_id in client.acked)

        assert {s for s, _g, _i in client.created[2:]} == {requests_stream_key("support"), requests_stream_key("ops")}
