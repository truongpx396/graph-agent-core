"""Tests for app/adapters/outbound/redis/queue.py — the Redis Streams queue mechanics between the
SSE-serving process and app/adapters/inbound/workers/agent_worker.py's agent workers
(GRAPH_PATTERNS.md pattern 43). A hand-rolled in-memory fake stands in for
a real Redis Stream (no live Redis needed), matching the rest of this
suite's hermetic discipline.

Every test that drives async queue calls is `async def` (pytest-asyncio's
`asyncio_mode = "auto"`, pyproject.toml) and awaits directly, instead of
each wrapping its own call in `asyncio.run(...)`.
"""
import asyncio
import json
import time

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from app.adapters.inbound.workers import streams
from app.adapters.outbound.redis import queue
from app.core import metrics
from app.platform import redis_client
from app.ports.outbound import jobs
from tests.conftest import TEST_CTX, metric_value
from tests.openapi_conformance import event_schema, load, validator


def _assert_stamped_just_now(stamp):
    """Every job the API publishes carries `enqueued_at` (epoch seconds): the worker's `agent_queue_wait_seconds` is measured from it (PRODUCTION_REVIEW.md R17)."""
    assert isinstance(stamp, float) and abs(time.time() - stamp) < 30



def _id_gt(a: str, b: str) -> bool:
    return tuple(int(x) for x in a.split("-")) > tuple(int(x) for x in b.split("-"))


class _FakePipeline:
    """redis-py's async pipeline: commands queue synchronously (they return the pipeline) and `execute()` runs them as one unit."""

    def __init__(self, client, transaction):
        self._client, self._transaction, self._queued = client, transaction, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __getattr__(self, command):
        def queue(*args, **kwargs):
            self._queued.append((command, args, kwargs))
            return self

        return queue

    async def execute(self):
        self._client.pipeline_runs.append((self._transaction, [command for command, _args, _kwargs in self._queued]))
        return [await getattr(self._client, command)(*args, **kwargs) for command, args, kwargs in self._queued]


class FakeRedis:
    """An in-memory stand-in for redis.asyncio.Redis covering exactly the
    Streams commands app/adapters/outbound/redis/queue.py/app/adapters/inbound/workers/agent_worker.py actually use."""

    def __init__(self):
        self.streams: dict[str, list[tuple[str, dict]]] = {}
        self.groups: dict[str, set[str]] = {}
        self.expiries: dict[str, int] = {}
        self.acked: list[str] = []
        self.ack_calls: list[tuple[str, str]] = []  # (stream, entry_id): which stream each ack went to
        self.deleted: list[str] = []
        self.kv: dict[str, str] = {}  # plain SET/GET/DELETE keys — the cancel flag
        self._counter = 0
        self._start_ms = int(time.time() * 1000)
        # entry_id -> simulated idle time in ms since last delivery/claim.
        # Real Redis derives this from a wall clock; tests instead set it
        # directly (e.g. `client._delivered[entry_id] = 999_999`) to
        # simulate "abandoned long enough to reclaim" without a fake clock.
        self._delivered: dict[str, int] = {}
        self._owner: dict[str, str] = {}  # entry_id -> the consumer it was last delivered or claimed to
        self.renewals: list[tuple[str, int]] = []  # (lock key, new lifetime in seconds) of each successful renewal
        self.lag_unknown = False  # Redis reports a null lag after entries were deleted from the middle of the unread range
        self.pipeline_runs: list[tuple[bool, list[str]]] = []  # (transaction, commands) of each execute()
        self.trims: list[tuple[str, str | None]] = []  # (stream, minid) of each XTRIM
        self.deleted_consumers: list[tuple[str, str, str]] = []  # (stream, group, consumer)

    def pipeline(self, transaction=True):
        return _FakePipeline(self, transaction)

    async def xdel(self, stream, *entry_ids):
        gone = set(entry_ids)
        before = len(self.streams.get(stream, []))
        self.streams[stream] = [(eid, f) for eid, f in self.streams.get(stream, []) if eid not in gone]
        return before - len(self.streams[stream])

    async def xtrim(self, name, maxlen=None, approximate=True, minid=None, limit=None):
        """Only MINID, the one form the workers use: drops every entry with an id below `minid`, pending or not, as the server does."""
        self.trims.append((name, minid))
        if minid is None:
            return 0
        before = len(self.streams.get(name, []))
        self.streams[name] = [(eid, f) for eid, f in self.streams.get(name, []) if not _id_gt(minid, eid)]
        return before - len(self.streams[name])

    async def xinfo_consumers(self, stream, group):
        """One row per consumer that was ever delivered an entry, with the entries it still owns unacknowledged."""
        live = {eid for eid, _fields in self.streams.get(stream, [])}
        names = set(self._owner.values())
        return [
            {"name": name, "idle": 0, "pending": len([e for e, owner in self._owner.items() if owner == name and e in live and e not in self.acked])}
            for name in sorted(names)
        ]

    async def xinfo_groups(self, stream):
        """The one row XINFO GROUPS gives each group: entries delivered and not acknowledged (`pending`) and added and not delivered (`lag`)."""
        live = [eid for eid, _fields in self.streams.get(stream, [])]
        pending = len([e for e in live if e in self._delivered and e not in self.acked])
        lag = len([e for e in live if e not in self._delivered])
        return [{"name": group, "consumers": 1, "pending": pending, "lag": None if self.lag_unknown else lag} for group in sorted(self.groups.get(stream, set()))]

    async def xgroup_delconsumer(self, stream, group, consumer):
        self.deleted_consumers.append((stream, group, consumer))
        return 0

    def _next_id(self) -> str:
        # Like a real server's: a millisecond timestamp, so a worker's age-based XTRIM treats these entries as the recent ones they are.
        self._counter += 1
        return f"{self._start_ms + self._counter}-0"

    async def xadd(self, stream, fields, maxlen=None, approximate=True):
        entry_id = self._next_id()
        self.streams.setdefault(stream, []).append((entry_id, dict(fields)))
        if maxlen is not None:
            self.streams[stream] = self.streams[stream][-maxlen:]
        return entry_id

    async def xgroup_create(self, stream, group, id="0", mkstream=False):
        self.streams.setdefault(stream, [])
        groups = self.groups.setdefault(stream, set())
        if group in groups:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        groups.add(group)

    async def xread(self, streams: dict, block=None, count=None):
        result = []
        for key, last_id in streams.items():
            entries = [(eid, f) for eid, f in self.streams.get(key, []) if _id_gt(eid, last_id)]
            if count:
                entries = entries[:count]
            if entries:
                result.append((key, entries))
        return result

    async def xrange(self, name, min="-", max="+", count=None):
        """Only the whole stream from its start, the one form the reader asks for."""
        return self.streams.get(name, [])[:count]

    async def xrevrange(self, name, max="+", min="-", count=None):
        """Only the whole stream from its end, the one form `turn_in_flight` asks for."""
        return list(reversed(self.streams.get(name, [])))[:count]

    async def xreadgroup(self, group, consumer, streams: dict, count=None, block=None):
        result = []
        for key in streams:
            entries = [
                (eid, f) for eid, f in self.streams.get(key, []) if eid not in self._delivered
            ]
            if count:
                entries = entries[:count]
            if entries:
                for eid, _ in entries:
                    self._delivered[eid] = 0
                    self._owner[eid] = consumer
                result.append((key, entries))
        return result

    async def xautoclaim(self, stream, group, consumer, min_idle_time, start_id="0-0", count=None):
        """Just enough of real XAUTOCLAIM for streams.py::reclaim_stale_entries: claims (and returns) every
        pending, unacked entry whose simulated idle time (see `_delivered`'s own docstring) is at least
        `min_idle_time` ms.
        """
        claimed = [
            (eid, f)
            for eid, f in self.streams.get(stream, [])
            if eid in self._delivered and eid not in self.acked and self._delivered[eid] >= min_idle_time
        ]
        if count:
            claimed = claimed[:count]
        for eid, _ in claimed:
            self._delivered[eid] = 0  # claimed entries reset to freshly-delivered
            self._owner[eid] = consumer
        return ["0-0", claimed, []]

    async def xack(self, stream, group, entry_id):
        self.acked.append(entry_id)
        self.ack_calls.append((stream, entry_id))

    async def ping(self):
        return True

    async def expire(self, key, seconds):
        self.expiries[key] = seconds

    async def delete(self, key):
        self.deleted.append(key)
        self.streams.pop(key, None)
        self.kv.pop(key, None)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        if ex is not None:
            self.expiries[key] = ex
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def exists(self, *keys):
        return sum(1 for key in keys if key in self.kv or key in self.streams)

    async def eval(self, script, numkeys, *keys_and_args):
        """Only ever called with streams.py's own scripts: `_RELEASE_LOCK_SCRIPT` (compare-and-delete), `_RENEW_LOCK_SCRIPT` (compare-and-extend) and
        `_TAKE_CANCEL_FLAG_SCRIPT` (keep a stop newer than the job, else delete). Reimplements just those, not a real Lua interpreter, same "just
        enough" scope as every other method here; tests/integration/test_queue_real_redis.py runs the real ones."""
        key, token = keys_and_args[0], keys_and_args[1]
        if script == streams._TAKE_CANCEL_FLAG_SCRIPT:
            if key in self.kv and float(self.kv[key]) >= float(token):
                return 1
            self.kv.pop(key, None)
            return 0
        if self.kv.get(key) != token:
            return 0
        if script == streams._RENEW_LOCK_SCRIPT:
            self.renewals.append((key, int(keys_and_args[2])))
            self.expiries[key] = int(keys_and_args[2])
            return 1
        del self.kv[key]
        return 1


class TestGetClient:
    def test_disables_the_socket_timeout_so_a_blocking_read_cannot_race_it(self, monkeypatch):
        """Regression guard: redis-py defaults socket_timeout to 5 seconds — verified empirically (a real `make
        agent-worker` smoke test against this app's own docker-compose Redis) that this races directly against
        XREAD/XREADGROUP's server-side BLOCK (5000ms here), so the client-side socket timed out and raised
        redis.exceptions.TimeoutError before Redis's own block window ever elapsed, on every real blocking
        read.
        """
        monkeypatch.setattr(redis_client, "_client", None)
        captured = {}

        class _FakeRedisClient:
            def __init__(self, *a, **kw):
                pass

        def fake_from_url(url, **kwargs):
            captured.update(kwargs)
            return _FakeRedisClient()

        monkeypatch.setattr(queue.redis.Redis, "from_url", staticmethod(fake_from_url))

        queue.get_client()

        assert captured.get("socket_timeout") is None
        assert "socket_timeout" in captured  # explicitly passed, not just absent


class TestEnsureConsumerGroup:
    async def test_creates_the_group_on_first_call(self):
        client = FakeRedis()
        await streams.ensure_consumer_group(client)
        assert jobs.CONSUMER_GROUP in client.groups[jobs.requests_stream_key("ecorp")]

    async def test_a_different_domain_gets_its_own_group_on_its_own_stream(self):
        client = FakeRedis()
        await streams.ensure_consumer_group(client, "support")
        assert jobs.CONSUMER_GROUP in client.groups[jobs.requests_stream_key("support")]
        # Never touched Ecorp's own stream/group at all.
        assert jobs.requests_stream_key("ecorp") not in client.groups

    async def test_is_idempotent_a_second_call_does_not_raise(self):
        client = FakeRedis()
        await streams.ensure_consumer_group(client)
        await streams.ensure_consumer_group(client)  # must not raise BUSYGROUP


class TestPublishRequest:
    async def test_enqueues_a_json_payload_with_every_field(self):
        client = FakeRedis()
        await queue.publish_request(
            client,
            request_id="r1",
            text="hello",
            thread_id="t1",
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
            require_approval=True,
        )
        entries = client.streams[jobs.requests_stream_key("ecorp")]
        assert len(entries) == 1
        payload = json.loads(entries[0][1]["payload"])
        _assert_stamped_just_now(payload.pop("enqueued_at"))
        assert payload == {
            "kind": "turn",
            "request_id": "r1",
            "text": "hello",
            "thread_id": "t1",
            "ctx": {"tenant": "ecorp", "principal": "p1", "claims": {}},
            "require_approval": True,
            "images": [],
            "unattended": False,
            "read_only": False,
            "autonomous": False,
        }

    async def test_an_unattended_job_says_so_on_the_payload_the_worker_reads(self):
        """The worker picks `astream_events_turn_unattended` off this flag; a job that lost it
        would end at an `approval_required` its channel cannot answer."""
        client = FakeRedis()
        await queue.publish_request(
            client,
            request_id="r1",
            text="hello",
            thread_id="t1",
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
            unattended=True,
        )
        payload = json.loads(client.streams[jobs.requests_stream_key("ecorp")][0][1]["payload"])
        assert payload["unattended"] is True

    async def test_carries_images_when_attached(self):
        client = FakeRedis()
        await queue.publish_request(
            client,
            request_id="r2",
            text="what is in this image?",
            thread_id="t1",
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
            images=["data:image/png;base64,abc123"],
        )
        payload = json.loads(client.streams[jobs.requests_stream_key("ecorp")][0][1]["payload"])
        assert payload["images"] == ["data:image/png;base64,abc123"]

    async def test_a_non_default_domain_lands_on_its_own_stream_not_ecorps(self):
        client = FakeRedis()
        await queue.publish_request(
            client,
            request_id="r3",
            text="my order hasn't shipped",
            thread_id="t1",
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
            domain="support",
        )
        assert jobs.requests_stream_key("ecorp") not in client.streams
        entries = client.streams[jobs.requests_stream_key("support")]
        assert len(entries) == 1
        assert json.loads(entries[0][1]["payload"])["request_id"] == "r3"


class TestPublishResumeRequest:
    async def test_enqueues_a_resume_job_onto_the_same_stream(self):
        """Same domain's requests stream as a new turn — one consumer
        group, one dispatch-by-kind in app/adapters/inbound/workers/agent_worker.py, not a
        second queue."""
        client = FakeRedis()
        await queue.publish_resume_request(
            client,
            request_id="r1",
            thread_id="t1",
            approved=True,
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
        )
        entries = client.streams[jobs.requests_stream_key("ecorp")]
        assert len(entries) == 1
        payload = json.loads(entries[0][1]["payload"])
        _assert_stamped_just_now(payload.pop("enqueued_at"))
        assert payload == {
            "kind": "resume",
            "request_id": "r1",
            "thread_id": "t1",
            "approved": True,
            "ctx": {"tenant": "ecorp", "principal": "p1", "claims": {}},
        }


class TestPublishCancelRequest:
    async def test_enqueues_a_cancel_job_onto_the_same_stream(self):
        client = FakeRedis()
        await queue.publish_cancel_request(
            client,
            request_id="r1",
            thread_id="t1",
            ctx={"tenant": "ecorp", "principal": "p1", "claims": {}},
        )
        entries = client.streams[jobs.requests_stream_key("ecorp")]
        assert len(entries) == 1
        payload = json.loads(entries[0][1]["payload"])
        _assert_stamped_just_now(payload.pop("enqueued_at"))
        assert payload == {
            "kind": "cancel",
            "request_id": "r1",
            "thread_id": "t1",
            "ctx": {"tenant": "ecorp", "principal": "p1", "claims": {}},
        }


class TestQueuedStatus:
    """The producer says a turn is queued (specs/025): the client can tell "no worker has this yet" from "the model is thinking"."""

    @pytest.mark.parametrize("publish", ["turn", "resume"])
    async def test_a_turn_and_a_resume_write_queued_in_the_same_transaction_as_the_job(self, publish):
        client = FakeRedis()
        calls = {
            "turn": lambda: queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX),
            "resume": lambda: queue.publish_resume_request(client, request_id="r1", thread_id="t1", approved=True, ctx=TEST_CTX),
        }

        await calls[publish]()

        # One MULTI, the status before the job: a worker can only write after it reads the job, so nothing can precede "queued".
        assert client.pipeline_runs == [(True, ["set", "xadd", "expire", "set", "xadd"])]
        ((_, fields),) = client.streams[jobs.results_stream_key("r1")]
        event = json.loads(fields["payload"])
        assert (event["type"], event["state"], "worker" in event) == ("status", "queued", False)
        assert client.expiries[jobs.results_stream_key("r1")] == jobs.RESULTS_STREAM_TTL_SECONDS
        document = load("openapi.json")
        validator(document, event_schema(document, "/chat/stream/queued", "post")).validate(event)

    async def test_a_cancel_has_no_status_it_is_answered_by_its_outcome(self):
        client = FakeRedis()

        await queue.publish_cancel_request(client, request_id="r1", thread_id="t1", ctx=TEST_CTX)

        assert jobs.results_stream_key("r1") not in client.streams
        assert len(client.streams[jobs.requests_stream_key("ecorp")]) == 1


class TestTurnInFlight:
    """Someone else who may read a conversation can find the turn running in it (RUNTIME_PATTERNS.md 165). A system run's request id went only to the
    pipeline that started it, so the team watching saw nothing until the run ended."""

    @staticmethod
    async def _event(client, request_id, event):
        await client.xadd(jobs.results_stream_key(request_id), {"payload": json.dumps(event)})

    async def test_a_conversation_nothing_was_published_on_has_none(self):
        assert await queue.turn_in_flight(FakeRedis(), "t1") is None

    async def test_a_job_still_in_the_queue_is_in_flight_but_not_running(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)

        assert await queue.turn_in_flight(client, "t1") == jobs.TurnInFlight(request_id="r1", running=False)

    async def test_once_a_worker_has_written_it_is_running(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)
        await self._event(client, "r1", jobs.status_event("started", worker="w1"))
        await self._event(client, "r1", {"type": "tool_start", "tool": "read_mail"})

        assert await queue.turn_in_flight(client, "t1") == jobs.TurnInFlight(request_id="r1", running=True)

    @pytest.mark.parametrize("last", ["done", "error", "approval_required"])
    async def test_a_turn_that_ended_or_paused_is_not_in_flight(self, last):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)
        await self._event(client, "r1", jobs.status_event("started"))
        await self._event(client, "r1", {"type": last})

        assert await queue.turn_in_flight(client, "t1") is None

    async def test_a_stream_that_expired_names_nothing_though_the_key_outlived_it(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)
        await client.delete(jobs.results_stream_key("r1"))

        assert await queue.turn_in_flight(client, "t1") is None

    async def test_the_resume_that_answered_a_pause_is_the_one_named(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)
        await self._event(client, "r1", {"type": "approval_required"})
        await queue.publish_resume_request(client, request_id="r2", thread_id="t1", approved=True, ctx=TEST_CTX)
        await queue.publish_cancel_request(client, request_id="r3", thread_id="t1", ctx=TEST_CTX)  # says nothing: answered by its outcome
        await self._event(client, "r2", jobs.status_event("started"))

        assert await queue.turn_in_flight(client, "t1") == jobs.TurnInFlight(request_id="r2", running=True)
        assert await queue.turn_in_flight(client, "t2") is None
        assert client.expiries[jobs.thread_turn_key("t1")] >= jobs.JOB_CLAIM_TTL_SECONDS, "it outlives a job's wait in the queue"


class TestCancelFlag:
    """The separate, per-thread (not per-request) mechanism POST
    /chat/cancel uses to stop an ACTIVELY STREAMING turn — see
    app/adapters/inbound/workers/agent_worker.py's cancel_check wiring."""

    async def test_is_cancelled_false_before_anything_is_set(self):
        client = FakeRedis()
        assert await streams.is_cancelled(client, "t1") is False

    async def test_set_then_is_cancelled_true(self):
        client = FakeRedis()
        await queue.set_cancel_flag(client, "t1")
        assert await streams.is_cancelled(client, "t1") is True

    async def test_set_flag_is_scoped_to_its_own_thread_id(self):
        client = FakeRedis()
        await queue.set_cancel_flag(client, "t1")
        assert await streams.is_cancelled(client, "t2") is False

    async def test_clear_removes_the_flag(self):
        client = FakeRedis()
        await queue.set_cancel_flag(client, "t1")
        await streams.clear_cancel_flag(client, "t1")
        assert await streams.is_cancelled(client, "t1") is False

    async def test_clear_on_a_never_set_thread_id_does_not_raise(self):
        client = FakeRedis()
        await streams.clear_cancel_flag(client, "never-set")  # must not raise


class TestThreadLock:
    """Mutual exclusion across job kinds on one thread_id — see queue.py's
    own module docstring for the checkpoint-fork race this exists to
    close."""

    async def test_acquire_succeeds_when_free(self):
        client = FakeRedis()
        assert await streams.acquire_thread_lock(client, "t1", "token-a") is True

    async def test_a_second_acquire_while_held_fails(self):
        client = FakeRedis()
        assert await streams.acquire_thread_lock(client, "t1", "token-a") is True
        assert await streams.acquire_thread_lock(client, "t1", "token-b") is False

    async def test_acquire_sets_a_ttl_so_a_crashed_holder_self_heals(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        assert client.expiries[jobs.thread_lock_key("t1")] == jobs.THREAD_LOCK_TTL_SECONDS

    async def test_release_then_acquire_by_someone_else_succeeds(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        await streams.release_thread_lock(client, "t1", "token-a")
        assert await streams.acquire_thread_lock(client, "t1", "token-b") is True

    async def test_release_with_the_wrong_token_does_not_remove_a_different_holders_lock(self):
        """The scenario the compare-and-delete script exists for: token-a's
        own lock already expired and token-b legitimately acquired it —
        token-a's (late) release must not evict token-b."""
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        del client.kv[jobs.thread_lock_key("t1")]  # simulate TTL expiry
        await streams.acquire_thread_lock(client, "t1", "token-b")

        await streams.release_thread_lock(client, "t1", "token-a")

        assert client.kv[jobs.thread_lock_key("t1")] == "token-b"

    async def test_locks_are_scoped_to_their_own_thread_id(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        assert await streams.acquire_thread_lock(client, "t2", "token-b") is True

    async def test_release_on_a_never_acquired_thread_id_does_not_raise(self):
        client = FakeRedis()
        await streams.release_thread_lock(client, "never-locked", "token-a")  # must not raise


class TestPublishResultAndReadResults:
    async def test_read_results_yields_events_in_order_and_stops_at_done(self):
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "token", "content": "Hel"})
        await streams.publish_result(client, "r1", {"type": "token", "content": "lo"})
        await streams.publish_result(client, "r1", {"type": "done"})
        events = [event async for event in queue.read_results(client, "r1")]
        assert events == [
            {"type": "token", "content": "Hel"},
            {"type": "token", "content": "lo"},
            {"type": "done"},
        ]

    async def test_read_results_stops_at_an_error_event_too(self):
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "error", "content": "boom"})
        events = [event async for event in queue.read_results(client, "r1")]
        assert events == [{"type": "error", "content": "boom"}]

    async def test_read_results_stops_at_approval_required_too(self):
        """approval_required is the last event a "turn" job's worker ever
        publishes for a paused turn (app/agent/runtime/stream.py::_run_graph_stream never
        yields anything after it) — without treating it as terminal here,
        this generator would block forever waiting for a "done"/"error"
        that will never come on THIS results stream (resuming is a
        separate job with its own — see publish_resume_request above)."""
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "token", "content": "hi"})
        await streams.publish_result(
            client, "r1", {"type": "approval_required", "tool_calls": []}
        )
        events = [event async for event in queue.read_results(client, "r1")]
        assert events == [
            {"type": "token", "content": "hi"},
            {"type": "approval_required", "tool_calls": []},
        ]

    async def test_read_results_ignores_events_from_a_different_request(self):
        client = FakeRedis()
        await streams.publish_result(client, "other", {"type": "token", "content": "nope"})
        await streams.publish_result(client, "r1", {"type": "done"})
        events = [event async for event in queue.read_results(client, "r1")]
        assert events == [{"type": "done"}]

    async def test_publish_result_refreshes_the_ttl_on_every_write(self):
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})
        await streams.publish_result(client, "r1", {"type": "done"})
        assert client.expiries[jobs.results_stream_key("r1")] == jobs.RESULTS_STREAM_TTL_SECONDS

    async def test_without_a_deadline_never_publishing_anything_would_hang(self):
        """Documents the exact bug first_event_deadline_seconds exists to
        close — not run to completion (it would hang the test suite):
        confirms FakeRedis's own xread returns instantly-empty rather than
        truly blocking, which is what makes the no-deadline loop below
        spin forever instead of eventually timing out on its own."""
        client = FakeRedis()
        response = await client.xread({jobs.results_stream_key("nobody-publishes-here"): "0"}, block=5000, count=10)
        assert response == []  # instant, not a real 5s block — see docstring above

    async def test_a_first_event_deadline_yields_one_error_event_and_stops(self):
        client = FakeRedis()  # nothing ever published to "r1"
        events = [
            event
            async for event in queue.read_results(client, "r1", first_event_deadline_seconds=0.05)
        ]
        assert len(events) == 1
        assert events[0]["type"] == "error"
        assert "r1" in events[0]["content"]

    async def test_a_first_event_deadline_never_fires_once_a_real_event_has_arrived(self):
        """The deadline only ever guards the wait for the FIRST event —
        once one real event has landed, a slow-but-genuinely-running job
        must not be cut short partway through."""
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})
        await streams.publish_result(client, "r1", {"type": "done"})

        events = [
            event
            async for event in queue.read_results(client, "r1", first_event_deadline_seconds=0.001)
        ]

        assert events == [
            {"type": "token", "content": "a"},
            {"type": "done"},
        ]

    async def test_a_job_nobody_took_ends_with_a_worker_unreachable_error_a_client_can_switch_on(self):
        """The one error event that carried only `content` (PRODUCTION_REVIEW.md R24)."""
        client = FakeRedis()

        events = [event async for event in queue.read_results(client, "r1", first_event_deadline_seconds=0.001)]

        assert len(events) == 1
        assert events[0]["code"] == "worker_unreachable"
        assert events[0]["message"] == events[0]["content"] and "agent-worker" in events[0]["content"]

    async def test_no_deadline_given_preserves_the_old_wait_forever_behavior(self):
        """Default (`first_event_deadline_seconds=None`) — every existing
        caller that doesn't opt in keeps its exact prior behavior."""
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "done"})
        events = [event async for event in queue.read_results(client, "r1")]
        assert events == [{"type": "done"}]


class _FlakyXRead(FakeRedis):
    """The first `failures` XREADs raise what a dropped connection raises; the rest read normally."""

    def __init__(self, failures, error=None):
        super().__init__()
        self.failures, self.attempts = failures, 0
        self.error = error or RedisConnectionError("Connection closed by server.")

    async def xread(self, streams, block=None, count=None):
        self.attempts += 1
        if self.failures:
            self.failures -= 1
            raise self.error
        return await super().xread(streams, block=block, count=count)


class TestReadResultsSurvivesABlip:
    """A Redis blip ended every open SSE response at once: `read_results` did a bare XREAD (PRODUCTION_REVIEW.md R07). The read is by `last_id` and
    changes nothing, so asking again is safe; the client-wide retry that would also re-send an XADD is deliberately NOT turned on."""

    async def test_read_results_survives_one_failed_read(self, monkeypatch):
        monkeypatch.setattr(queue, "READ_RETRY_PAUSE_SECONDS", 0.001)
        before = metric_value(metrics.agent_worker_queue_read_failed_total, queue="results")
        client = _FlakyXRead(failures=1)
        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})
        await streams.publish_result(client, "r1", {"type": "done"})

        events = [event async for event in queue.read_results(client, "r1")]

        assert events == [{"type": "token", "content": "a"}, {"type": "done"}]
        assert metric_value(metrics.agent_worker_queue_read_failed_total, queue="results") == before + 1

    async def test_it_resumes_from_the_last_event_it_delivered_not_from_the_start(self, monkeypatch):
        monkeypatch.setattr(queue, "READ_RETRY_PAUSE_SECONDS", 0.001)

        class _FailsAfterTheFirstBatch(_FlakyXRead):
            async def xread(self, streams, block=None, count=None):
                if self.attempts == 1:  # the second read, after one event was delivered
                    self.failures = 1
                return await super().xread(streams, block=block, count=1)

        client = _FailsAfterTheFirstBatch(failures=0)
        for event in ({"type": "token", "content": "a"}, {"type": "token", "content": "b"}, {"type": "done"}):
            await streams.publish_result(client, "r1", event)

        events = [event async for event in queue.read_results(client, "r1")]

        assert [e.get("content") for e in events if e["type"] == "token"] == ["a", "b"], "no event twice, none missed"

    async def test_it_gives_up_after_three_failed_reads_in_a_row_and_raises_what_redis_raised(self, monkeypatch):
        monkeypatch.setattr(queue, "READ_RETRY_PAUSE_SECONDS", 0.001)
        client = _FlakyXRead(failures=10)

        with pytest.raises(RedisConnectionError):
            [event async for event in queue.read_results(client, "r1")]

        assert client.attempts == 3

    async def test_a_rejected_command_is_not_retried(self, monkeypatch):
        client = _FlakyXRead(failures=10, error=ResponseError("WRONGTYPE"))

        with pytest.raises(ResponseError):
            [event async for event in queue.read_results(client, "r1")]

        assert client.attempts == 1


class TestDeleteResultsStream:
    async def test_deletes_the_key(self):
        client = FakeRedis()
        await streams.publish_result(client, "r1", {"type": "done"})
        await queue.delete_results_stream(client, "r1")
        assert jobs.results_stream_key("r1") in client.deleted

    async def test_never_raises_even_if_the_client_errors(self):
        class _RaisingClient(FakeRedis):
            async def delete(self, key):
                raise RuntimeError("connection reset")

        await queue.delete_results_stream(_RaisingClient(), "r1")  # must not raise


class TestReclaimStaleEntries:
    """queue.py's crash-recovery primitive: finds entries a dead worker
    claimed but never acked. See app/adapters/inbound/workers/agent_worker.py's/
    app/adapters/inbound/workers/ingest_worker.py's own `_reclaim_loop` for the policy
    built on top of this (never blindly redeliver — surface + dead-letter);
    this only tests the Streams mechanics."""

    async def test_an_entry_idle_past_the_threshold_is_claimed(self):
        client = FakeRedis()
        entry_id = await client.xadd("s", {"payload": "p1"})
        await client.xreadgroup("g", "c1", {"s": ">"})  # delivered, now pending
        client._delivered[entry_id] = 999_999  # simulate: abandoned a long time ago

        claimed = await streams.reclaim_stale_entries(
            client, stream="s", group="g", consumer="c2", min_idle_ms=100
        )

        assert [eid for eid, _ in claimed] == [entry_id]

    async def test_an_entry_still_within_the_idle_threshold_is_left_alone(self):
        """A job genuinely still being worked (not yet idle long enough to
        presume its worker dead) must not be swept up — that would race a
        live, in-progress handler."""
        client = FakeRedis()
        entry_id = await client.xadd("s", {"payload": "p1"})
        await client.xreadgroup("g", "c1", {"s": ">"})
        client._delivered[entry_id] = 50  # only just delivered

        claimed = await streams.reclaim_stale_entries(
            client, stream="s", group="g", consumer="c2", min_idle_ms=100_000
        )

        assert claimed == []

    async def test_an_already_acked_entry_is_never_reclaimed(self):
        client = FakeRedis()
        entry_id = await client.xadd("s", {"payload": "p1"})
        await client.xreadgroup("g", "c1", {"s": ">"})
        client._delivered[entry_id] = 999_999
        await client.xack("s", "g", entry_id)

        claimed = await streams.reclaim_stale_entries(
            client, stream="s", group="g", consumer="c2", min_idle_ms=100
        )

        assert claimed == []

    async def test_a_never_delivered_entry_is_not_reclaimed(self):
        """A fresh, still-queued entry (never even read by xreadgroup) has
        no pending-entry idle time at all — nothing to reclaim."""
        client = FakeRedis()
        await client.xadd("s", {"payload": "p1"})

        claimed = await streams.reclaim_stale_entries(
            client, stream="s", group="g", consumer="c2", min_idle_ms=0
        )

        assert claimed == []


class TestPublishDeadLetter:
    async def test_archives_the_payload_under_the_streams_own_dead_letter_key(self):
        client = FakeRedis()
        await streams.publish_dead_letter(
            client,
            requests_stream=jobs.requests_stream_key("ecorp"),
            entry_id="7-0",
            payload={"kind": "turn", "request_id": "r1"},
            reason="worker_lost",
        )
        entries = client.streams[streams.dead_letter_stream_key(jobs.requests_stream_key("ecorp"))]
        assert len(entries) == 1
        fields = entries[0][1]
        assert fields["original_entry_id"] == "7-0"
        assert fields["reason"] == "worker_lost"
        assert json.loads(fields["payload"]) == {"kind": "turn", "request_id": "r1"}

    async def test_is_capped_by_maxlen(self):
        client = FakeRedis()
        for i in range(streams.DEAD_LETTER_MAXLEN + 10):
            await streams.publish_dead_letter(
                client,
                requests_stream="s",
                entry_id=f"{i}-0",
                payload={},
                reason="worker_lost",
            )
        assert len(client.streams[streams.dead_letter_stream_key("s")]) <= streams.DEAD_LETTER_MAXLEN


class TestRepublishJob:
    """The recovery half of a reclaim decided safe to retry — see
    app/adapters/inbound/workers/agent_worker.py::_handle_reclaimed_job for the safety
    decision this is only the mechanics for."""

    async def test_publishes_a_fresh_entry_with_the_same_payload(self):
        client = FakeRedis()
        payload = {"kind": "turn", "request_id": "r1", "thread_id": "t1"}

        await streams.republish_job(client, requests_stream="s", payload=payload)

        entries = client.streams["s"]
        assert len(entries) == 1
        republished = json.loads(entries[0][1]["payload"])
        assert republished["request_id"] == "r1"
        assert republished["thread_id"] == "t1"

    async def test_stamps_and_increments_the_reclaim_attempts_counter(self):
        client = FakeRedis()
        payload = {"kind": "turn", "request_id": "r1"}

        await streams.republish_job(client, requests_stream="s", payload=payload)
        first = json.loads(client.streams["s"][0][1]["payload"])
        assert first[streams.RECLAIM_ATTEMPTS_FIELD] == 1

        # A second retry (e.g. a still-crashing worker) increments again,
        # rather than resetting — this is what agent_worker.py's own
        # MAX_AUTO_RECLAIM_RETRIES cap compares against.
        await streams.republish_job(client, requests_stream="s", payload=first)
        second = json.loads(client.streams["s"][1][1]["payload"])
        assert second[streams.RECLAIM_ATTEMPTS_FIELD] == 2

    async def test_mutates_the_passed_in_payload_dict_in_place(self):
        """agent_worker.py relies on this: it reads payload["kind"]/
        thread_id etc. from the SAME dict both before and after calling
        this, so the attempts counter must land on that object, not a copy."""
        client = FakeRedis()
        payload = {"kind": "cancel", "request_id": "r1"}

        await streams.republish_job(client, requests_stream="s", payload=payload)

        assert payload[streams.RECLAIM_ATTEMPTS_FIELD] == 1


class TestTurnQueueAdapter:
    """`RedisTurnQueue` is the `TurnQueue` port (`app/ports/outbound/jobs.py`) over this module's functions: the API reaches the queue only through it."""

    CTX = {"tenant": "ecorp", "principal": "p1", "claims": {}}

    @pytest.fixture
    def adapter(self, monkeypatch):
        client = FakeRedis()
        monkeypatch.setattr(queue, "get_client", lambda: client)
        return queue.RedisTurnQueue(), client

    async def test_a_published_turn_lands_on_its_domains_requests_stream(self, adapter):
        turn_queue, client = adapter

        await turn_queue.publish_request(request_id="r1", text="hi", thread_id="t1", ctx=self.CTX, domain="support", unattended=True)

        payload = json.loads(client.streams[jobs.requests_stream_key("support")][0][1]["payload"])
        assert (payload["kind"], payload["request_id"], payload["unattended"]) == ("turn", "r1", True)
        assert jobs.requests_stream_key("ecorp") not in client.streams

    async def test_a_resume_and_a_cancel_are_jobs_on_the_same_stream(self, adapter):
        turn_queue, client = adapter

        await turn_queue.publish_resume_request(request_id="r2", thread_id="t1", approved=False, ctx=self.CTX)
        await turn_queue.publish_cancel_request(request_id="r3", thread_id="t1", ctx=self.CTX)

        kinds = [json.loads(fields["payload"])["kind"] for _, fields in client.streams[jobs.requests_stream_key("ecorp")]]
        assert kinds == ["resume", "cancel"]

    async def test_the_events_a_worker_publishes_come_back_through_read_results(self, adapter):
        turn_queue, client = adapter
        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})
        await streams.publish_result(client, "r1", {"type": "done"})

        assert [event["type"] async for event in turn_queue.read_results("r1")] == ["token", "done"]

    async def test_a_cancel_flag_set_through_the_port_is_seen_by_the_worker(self, adapter):
        turn_queue, client = adapter

        await turn_queue.set_cancel_flag("t1")

        assert await streams.is_cancelled(client, "t1")
        assert not await streams.is_cancelled(client, "another-thread")

    async def test_a_repeated_submission_reuses_the_first_attempts_request_id_until_it_is_released(self, adapter):
        turn_queue, _ = adapter
        claim = {"thread_id": "t", "digest": "d", "ttl_seconds": 60}

        assert await turn_queue.claim_or_get_existing_submission(request_id="r1", **claim) == ("r1", True)
        assert await turn_queue.claim_or_get_existing_submission(request_id="r2", **claim) == ("r1", False)
        await turn_queue.release_submission_claim(thread_id="t", digest="d")
        assert await turn_queue.claim_or_get_existing_submission(request_id="r3", **claim) == ("r3", True)

    async def test_ping_reaches_the_server_and_a_dead_one_raises(self, adapter, monkeypatch):
        turn_queue, client = adapter
        await turn_queue.ping()

        async def down():
            raise ConnectionError("redis is down")

        monkeypatch.setattr(client, "ping", down)
        with pytest.raises(ConnectionError):
            await turn_queue.ping()


class TestIsThreadBusy:
    """PRODUCTION_REVIEW.md R11: the owner's delete of a conversation refuses while a turn holds its lock. It READS the lock; it never takes or frees it."""

    async def test_a_conversation_whose_lock_a_worker_holds_is_busy(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")

        assert await queue.is_thread_busy(client, "t1") is True

    async def test_a_conversation_nobody_holds_is_not_busy_including_after_the_worker_releases_it(self):
        client = FakeRedis()
        assert await queue.is_thread_busy(client, "t1") is False

        await streams.acquire_thread_lock(client, "t1", "token-a")
        await streams.release_thread_lock(client, "t1", "token-a")

        assert await queue.is_thread_busy(client, "t1") is False

    async def test_another_conversations_lock_does_not_make_this_one_busy(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t2", "token-a")

        assert await queue.is_thread_busy(client, "t1") is False

    async def test_asking_changes_nothing(self):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        before = dict(client.kv), dict(client.expiries)

        await queue.is_thread_busy(client, "t1")
        await queue.is_thread_busy(client, "t9")

        assert (dict(client.kv), dict(client.expiries)) == before

    async def test_the_adapter_class_reads_through_the_clients_it_is_given(self, monkeypatch):
        client = FakeRedis()
        await streams.acquire_thread_lock(client, "t1", "token-a")
        monkeypatch.setattr(queue, "get_client", lambda: client)

        assert await queue.RedisTurnQueue().is_thread_busy("t1") is True
        assert await queue.RedisTurnQueue().is_thread_busy("t2") is False


class _SuspendingXRead(FakeRedis):
    """A real `XREAD ... BLOCK` waits; the base fake answers at once, so a reader on an empty stream would spin without ever yielding to the loop, and a
    timeout around it could never fire. This one gives the loop a turn when there is nothing to return."""

    async def xread(self, streams, block=None, count=None):
        result = await super().xread(streams, block=block, count=count)
        if not result:
            await asyncio.sleep(0.005)
        return result


class TestAJobNobodyTookIsWithdrawn:
    """A client told `worker_unreachable` used to be overtaken: the job stayed queued, ran when a worker was free, and sending the request again ran it
    twice (pattern 117)."""

    async def test_the_job_never_runs_and_every_reader_is_told_the_same(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t1", ctx=TEST_CTX)

        events = [event async for event in queue.read_results(client, "r1", first_event_deadline_seconds=0.01)]

        assert [e.get("code") for e in events if e["type"] == "error"] == ["worker_unreachable"] and "will not run" in events[-1]["content"]
        assert await streams.claim_job(client, "r1") is False, "a worker that gets to it now must not run it"
        later = [event async for event in queue.read_results(client, "r1", first_event_deadline_seconds=5)]
        assert later == events, "a second reader finds the same ending in the stream, without waiting for a deadline of its own"

    async def test_a_job_a_worker_claimed_gets_one_more_wait_and_its_events_are_read(self):
        class _StartsDuringTheSecondWait(_SuspendingXRead):
            async def get(self, key):
                if key == jobs.job_claim_key("r1") and self.kv.get(key) == jobs.JOB_TAKEN:
                    await streams.publish_result(self, "r1", {"type": "done"})  # it was only just starting
                return await super().get(key)

        client = _StartsDuringTheSecondWait()
        await streams.claim_job(client, "r1")

        events = [event async for event in queue.read_results(client, "r1", block_ms=1, first_event_deadline_seconds=0.02)]

        assert events == [{"type": "done"}] and client.kv[jobs.job_claim_key("r1")] == jobs.JOB_TAKEN

    async def test_a_claimant_that_never_shows_itself_is_given_up_on_and_its_job_will_not_run_again(self):
        client = _SuspendingXRead()
        await streams.claim_job(client, "r1")  # and then the worker died: no lock, no event

        events = [event async for event in queue.read_results(client, "r1", block_ms=1, first_event_deadline_seconds=0.02)]

        assert [e["code"] for e in events] == ["worker_unreachable"]
        assert await streams.claim_job(client, "r1") is False, "the reclaim that comes minutes later must drop it"

    async def test_a_job_run_again_after_a_crash_finds_its_own_claim(self):
        client = FakeRedis()
        assert await streams.claim_job(client, "r1") is True
        assert await streams.claim_job(client, "r1") is True

    async def test_a_repeat_of_a_withdrawn_submission_is_a_new_one_and_only_one_repeat_starts_it(self):
        client = FakeRedis()
        claim = {"thread_id": "t", "digest": "d", "ttl_seconds": 60}
        await queue.claim_or_get_existing_submission(client, request_id="r1", **claim)
        [event async for event in queue.read_results(client, "r1", first_event_deadline_seconds=0.01)]

        assert await queue.claim_or_get_existing_submission(client, request_id="r2", **claim) == ("r2", True)
        client.kv[queue._submission_dedup_key("t", "d")] = "r1"  # as a repeat that read the old claim just before r2 was written
        assert await queue.claim_or_get_existing_submission(client, request_id="r3", **claim) == ("r2", False)


class TestReadResultsFromAPosition:
    """PRODUCTION_REVIEW.md R13: each event comes with its stream entry id, and a reader can start after a position it last saw."""

    async def _turn(self, client, request_id="r1", words=("a", "b", "c")):
        for word in words:
            await streams.publish_result(client, request_id, {"type": "token", "content": word})
        await streams.publish_result(client, request_id, {"type": "done"})

    async def test_every_event_comes_with_the_entry_id_it_was_stored_under(self):
        client = FakeRedis()
        await self._turn(client)

        pairs = [pair async for pair in queue.read_results_from(client, "r1")]

        assert [event["type"] for _, event in pairs] == ["token", "token", "token", "done"]
        assert [entry_id for entry_id, _ in pairs] == [entry_id for entry_id, _ in client.streams[jobs.results_stream_key("r1")]]

    async def test_reading_after_an_id_returns_only_the_later_events(self):
        client = FakeRedis()
        await self._turn(client)
        pairs = [pair async for pair in queue.read_results_from(client, "r1")]
        second_id = pairs[1][0]

        later = [pair async for pair in queue.read_results_from(client, "r1", after=second_id)]

        assert [event.get("content") for _, event in later if event["type"] == "token"] == ["c"]
        assert later[-1][1] == {"type": "done"}
        assert all(entry_id != second_id for entry_id, _ in later), "the event the client already has is not sent again"

    async def test_reading_after_the_last_event_of_a_finished_turn_returns_nothing_more_to_wait_for_than_its_end(self):
        client = _SuspendingXRead()
        await self._turn(client)
        last_id = [pair async for pair in queue.read_results_from(client, "r1")][-1][0]

        # Nothing is after the terminal event, so a reader starting there waits for what never comes: the caller bounds it, as every read of a live stream is.
        generator = queue.read_results_from(client, "r1", after=last_id, block_ms=1)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(generator), timeout=0.2)

    async def test_read_results_is_still_the_events_alone(self):
        client = FakeRedis()
        await self._turn(client, words=("a",))

        assert [event async for event in queue.read_results(client, "r1")] == [{"type": "token", "content": "a"}, {"type": "done"}]

    async def test_the_first_event_deadline_applies_from_the_start(self):
        client = FakeRedis()

        pairs = [pair async for pair in queue.read_results_from(client, "r1", first_event_deadline_seconds=0.0)]

        assert [event["code"] for _, event in pairs] == ["worker_unreachable"]

    async def test_it_does_not_apply_when_the_reader_resumes_from_a_position_because_a_quiet_stretch_is_a_tool_not_a_missing_worker(self):
        client = _SuspendingXRead()
        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})
        first_id = client.streams[jobs.results_stream_key("r1")][0][0]
        generator = queue.read_results_from(client, "r1", after=first_id, block_ms=1, first_event_deadline_seconds=0.0)

        with pytest.raises(TimeoutError):  # waits for the next event instead of reporting the job lost
            await asyncio.wait_for(anext(generator), timeout=0.2)


class TestWhoOwnsARequestId:
    """The results stream carries no owner. The publisher stores the conversation each request id belongs to, for the stream's lifetime, so a re-read can be
    authorized (PRODUCTION_REVIEW.md R13)."""

    @pytest.mark.parametrize("publish", ["turn", "resume", "cancel", "compact"])
    async def test_every_kind_of_job_records_the_conversation_before_it_is_published(self, publish):
        client = FakeRedis()
        calls = {
            "turn": lambda: queue.publish_request(client, request_id="r1", text="hi", thread_id="t-9", ctx=TEST_CTX),
            "resume": lambda: queue.publish_resume_request(client, request_id="r1", thread_id="t-9", approved=True, ctx=TEST_CTX),
            "cancel": lambda: queue.publish_cancel_request(client, request_id="r1", thread_id="t-9", ctx=TEST_CTX),
            "compact": lambda: queue.publish_compact_request(client, request_id="r1", thread_id="t-9", ctx=TEST_CTX),
        }

        await calls[publish]()

        assert client.kv[jobs.request_thread_key("r1")] == "t-9"
        assert client.expiries[jobs.request_thread_key("r1")] == jobs.RESULTS_STREAM_TTL_SECONDS

    async def test_the_owner_is_readable_and_an_unknown_id_has_none(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t-9", ctx=TEST_CTX)

        assert await queue.thread_of_request(client, "r1") == "t-9"
        assert await queue.thread_of_request(client, "never") is None

    async def test_every_event_a_worker_publishes_refreshes_the_owners_lifetime_with_the_streams(self):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t-9", ctx=TEST_CTX)
        client.expiries.clear()

        await streams.publish_result(client, "r1", {"type": "token", "content": "a"})

        assert client.expiries[jobs.results_stream_key("r1")] == jobs.RESULTS_STREAM_TTL_SECONDS
        assert client.expiries[jobs.request_thread_key("r1")] == jobs.RESULTS_STREAM_TTL_SECONDS, "the owner must outlive a turn as long as its events do"

    async def test_the_adapter_class_reads_the_position_and_the_owner_through_the_client(self, monkeypatch):
        client = FakeRedis()
        await queue.publish_request(client, request_id="r1", text="hi", thread_id="t-9", ctx=TEST_CTX)
        await streams.publish_result(client, "r1", {"type": "done"})
        monkeypatch.setattr(queue, "get_client", lambda: client)

        assert await queue.RedisTurnQueue().thread_of_request("r1") == "t-9"
        pairs = [pair async for pair in queue.RedisTurnQueue().read_results_from("r1")]
        assert [event["type"] for _, event in pairs] == ["status", "done"]
