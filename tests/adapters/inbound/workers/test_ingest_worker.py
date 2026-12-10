"""Tests for app/adapters/inbound/workers/ingest_worker.py's process_job — the production
ingestion pipeline's queue consumer. object_store.download_bytes and the
extractors are monkeypatched so these never touch a real MinIO/PDF/DOCX;
ingestor.ingest_text is monkeypatched too, so these test the
download -> extract -> ingest WIRING, not any of those three pieces'
own logic (each already has its own dedicated tests).
"""
import asyncio
import contextlib
import json
import os
import signal
import threading
import time

import pytest
import redis.asyncio as redis_module

from app.adapters.inbound.workers import ingest_streams, ingest_worker
from app.adapters.inbound.workers.streams import dead_letter_stream_key
from app.adapters.outbound.minio import object_store as minio_object_store
from app.core import metrics
from app.ports.outbound import jobs
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.conftest import metric_value as _count

TEST_CTX = {"tenant": "ecorp", "principal": "p1", "claims": {}}


def _async_ingest_text_returning(chunk_count):
    """`ingestor.ingest_text` is `async def` now (awaited directly by
    process_job, no more `asyncio.to_thread` bridge) — a plain sync
    lambda standing in for it would make `await ingestor.ingest_text(...)`
    try to await a bare int and raise `TypeError`."""

    async def fake_ingest_text(*a, **kw):
        return chunk_count

    return fake_ingest_text


def _entry(job_id="j1", filename="report.pdf", object_key="ecorp/abc-report.pdf", topic=None, ctx=None, enqueued_at=None, **extra):
    payload = {
        **extra,
        "job_id": job_id,
        "object_key": object_key,
        "filename": filename,
        "content_type": "application/pdf",
        "ctx": ctx or TEST_CTX,
        "topic": topic,
    }
    if enqueued_at is not None:
        payload["enqueued_at"] = enqueued_at
    payload = json.dumps(payload)
    return "0-1", {"payload": payload}  # never an id FakeRedis hands out (timestamps): an ack now removes the entry by id


class TestProcessJob:
    async def test_happy_path_downloads_extracts_ingests_and_publishes_done(self, monkeypatch):
        captured = {}

        monkeypatch.setattr(
            minio_object_store, "download_bytes", lambda key: (captured.setdefault("key", key), b"pdf-bytes")[1]
        )

        def fake_extract_pdf(data):
            captured["extracted_from"] = data
            return "Refund policy: 30 days."

        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", fake_extract_pdf)

        async def fake_ingest_text(text, title, ctx, source, topic=None, on_progress=None, *, ingest_id=None, queued_at=None, domains=None):
            captured.update(text=text, title=title, ctx=ctx, source=source, topic=topic, ingest_id=ingest_id, queued_at=queued_at)
            return 3

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", fake_ingest_text)

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j1", filename="report.pdf", topic="company")

        await ingest_worker.process_job(client, entry_id, fields)

        assert captured["key"] == "ecorp/abc-report.pdf"
        assert captured["extracted_from"] == b"pdf-bytes"
        assert captured["text"] == "Refund policy: 30 days."
        assert captured["title"] == "report"
        assert captured["source"] == "upload:report.pdf"
        assert captured["topic"] == "company"
        assert captured["ctx"] == TEST_CTX

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j1")]]
        assert events == [{"type": "started"}, {"type": "done", "chunks": 3}]
        assert client.acked == [entry_id]

    @pytest.mark.parametrize(("queued", "written"), [({"domains": ["support", "support-public"]}, ["support", "support-public"]), ({"domains": None}, None), ({}, None)])
    async def test_the_documents_domain_tags_reach_the_ingest(self, monkeypatch, queued, written):
        """Pattern 171. A job queued before tags existed has no `domains` key and is written untagged, as it always was."""
        captured = {}
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")

        async def fake_ingest_text(text, title, ctx, source, topic=None, on_progress=None, *, ingest_id=None, queued_at=None, domains=None):
            captured["domains"] = domains
            return 1

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", fake_ingest_text)

        await ingest_worker.process_job(FakeRedis(), *_entry(**queued))

        assert captured["domains"] == written

    async def test_the_upload_replaces_older_versions_ordered_by_when_it_was_queued(self, monkeypatch):
        """PRODUCTION_REVIEW.md R18: the job id names the ingest (stable across a reclaim, so a retry lands on the same ids) and the API's `enqueued_at` orders it,
        so a job a crash made run again is not newer than an upload made after it."""
        captured = {}
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")

        async def fake_ingest_text(text, title, ctx, source, topic=None, on_progress=None, *, ingest_id=None, queued_at=None, domains=None):
            captured.update(source=source, ingest_id=ingest_id, queued_at=queued_at)
            return 1

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", fake_ingest_text)
        entry_id, fields = _entry(job_id="j-77", filename="handbook.pdf", enqueued_at=1_700_000_000.25)

        await ingest_worker.process_job(FakeRedis(), entry_id, fields)

        assert captured == {"source": "upload:handbook.pdf", "ingest_id": "j-77", "queued_at": 1_700_000_000.25}

    async def test_a_job_queued_before_the_field_existed_is_still_ingested_and_counts_as_queued_now(self, monkeypatch):
        captured = {}
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")

        async def fake_ingest_text(text, title, ctx, source, topic=None, on_progress=None, *, ingest_id=None, queued_at=None, domains=None):
            captured.update(ingest_id=ingest_id, queued_at=queued_at)
            return 1

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", fake_ingest_text)
        entry_id, fields = _entry(job_id="old-job")

        await ingest_worker.process_job(FakeRedis(), entry_id, fields)

        assert captured == {"ingest_id": "old-job", "queued_at": None}

    async def test_ingest_texts_progress_callback_publishes_progress_events_in_order(self, monkeypatch):
        """Proves progress events reach the results stream WHILE ingest_text
        is still "running" (simulated here by awaiting on_progress twice
        before returning), in order, before the terminal `done` event, not
        collected and only visible afterward — on_progress publishes
        directly via Redis I/O awaited in place (no more
        asyncio.run_coroutine_threadsafe bridge; see _make_progress_reporter's
        own docstring for why that bridge is gone now that ingest_text
        itself is native async instead of running via asyncio.to_thread)."""
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")

        async def fake_ingest_text(text, title, ctx, source, topic=None, on_progress=None, **_):
            await on_progress(200, 570)
            await on_progress(570, 570)
            return 570

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", fake_ingest_text)

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j8")

        await ingest_worker.process_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j8")]]
        assert events == [
            {"type": "started"},
            {"type": "progress", "done": 200, "total": 570},
            {"type": "progress", "done": 570, "total": 570},
            {"type": "done", "chunks": 570},
        ]

    async def test_docx_dispatches_to_the_docx_extractor(self, monkeypatch):
        captured = {}
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"docx-bytes")
        monkeypatch.setitem(
            ingest_worker.EXTRACTORS_BY_SUFFIX, ".docx", lambda data: captured.setdefault("called", True) or "text"
        )
        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", _async_ingest_text_returning(1))

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j2", filename="notes.docx", object_key="ecorp/xyz-notes.docx")

        await ingest_worker.process_job(client, entry_id, fields)

        assert captured.get("called") is True

    async def test_unsupported_file_type_publishes_an_error_and_acks(self, monkeypatch):
        client = FakeRedis()
        entry_id, fields = _entry(job_id="j3", filename="spreadsheet.xlsx", object_key="k")

        await ingest_worker.process_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j3")]]
        assert events[0] == {"type": "started"}
        assert events[1]["type"] == "error"
        assert ".xlsx" in events[1]["content"]
        assert client.acked == [entry_id]

    async def test_a_download_failure_publishes_an_error_and_still_acks(self, monkeypatch):
        def failing_download(key):
            raise RuntimeError("MinIO unreachable")

        monkeypatch.setattr(minio_object_store, "download_bytes", failing_download)

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j4")

        await ingest_worker.process_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j4")]]
        assert events[-1] == {"type": "error", "content": "MinIO unreachable"}
        assert client.acked == [entry_id]

    async def test_an_extraction_failure_publishes_an_error_and_still_acks(self, monkeypatch):
        from app.ingestion.extractors import ExtractionFailedError

        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"garbage")

        def failing_extract(data):
            raise ExtractionFailedError("could not parse PDF: bad xref")

        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", failing_extract)

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j5")

        await ingest_worker.process_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j5")]]
        assert events[-1]["type"] == "error"
        assert "could not parse PDF" in events[-1]["content"]
        assert client.acked == [entry_id]

    async def test_an_ingest_refusal_publishes_an_error_and_still_acks(self, monkeypatch):
        """ingest_text itself refuses (e.g. an invalid ctx, though that
        shouldn't happen given this worker always forwards a real one) —
        the SAME "report as an error, still ack" contract applies
        regardless of which stage in the pipeline actually failed."""
        from app.ingestion.ingestor import IngestRefusedError

        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "some text")

        def refusing_ingest(*a, **kw):
            raise IngestRefusedError("a valid tenant+principal ctx is required to ingest content")

        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", refusing_ingest)

        client = FakeRedis()
        entry_id, fields = _entry(job_id="j6")

        await ingest_worker.process_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j6")]]
        assert events[-1]["type"] == "error"
        assert client.acked == [entry_id]


class TestRunLoop:
    async def test_processes_one_job_end_to_end_via_the_consumer_group(self, monkeypatch):
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")
        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", _async_ingest_text_returning(5))
        client = FakeRedis()
        monkeypatch.setattr(ingest_worker, "get_client", lambda: client)

        async def _run_one_iteration():
            await ingest_streams.ensure_consumer_group(client)
            entry_id, fields = _entry(job_id="j7")
            client.streams[jobs.INGEST_REQUESTS_STREAM].append((entry_id, fields))
            response = await client.xreadgroup(
                jobs.INGEST_CONSUMER_GROUP,
                ingest_worker.CONSUMER_NAME,
                {jobs.INGEST_REQUESTS_STREAM: ">"},
                count=1,
            )
            _, entries = response[0]
            for eid, f in entries:
                await ingest_worker.process_job(client, eid, f)

        await _run_one_iteration()

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j7")]]
        assert events == [{"type": "started"}, {"type": "done", "chunks": 5}]

    async def test_sizes_the_default_executor_to_max_concurrency(self, monkeypatch):
        """The loop's default executor (what asyncio.to_thread borrows from) has no relationship to
        _MAX_CONCURRENCY out of the box — Python's own default is min(32, cpu_count+4), unrelated to this
        app's own concurrency setting and hard-capped at 32 regardless of host (see run()'s own comment).
        """
        client = FakeRedis()
        monkeypatch.setattr(ingest_worker, "get_client", lambda: client)

        # FakeRedis.xreadgroup has no internal `await` — calling it never
        # actually suspends the coroutine, so run()'s `while` loop would
        # busy-spin forever without ever yielding back to the event loop
        # (starving even the asyncio.sleep(0.05)/task.cancel() below). A
        # real await point here is what lets this test's own cancellation
        # actually take effect.
        real_xreadgroup = client.xreadgroup

        async def yielding_xreadgroup(*a, **kw):
            await asyncio.sleep(0)
            return await real_xreadgroup(*a, **kw)

        client.xreadgroup = yielding_xreadgroup

        captured = {}

        async def _run_briefly():
            # Patched on the LOOP INSTANCE, not the class — set_default_executor
            # is implemented on BaseEventLoop (concrete), not AbstractEventLoop,
            # so a class-level patch on the abstract base is silently never hit.
            loop = asyncio.get_running_loop()
            real_set_default_executor = loop.set_default_executor

            def spy_set_default_executor(executor):
                captured["max_workers"] = executor._max_workers
                return real_set_default_executor(executor)

            loop.set_default_executor = spy_set_default_executor

            task = asyncio.create_task(ingest_worker.run())
            await asyncio.sleep(0.05)  # let run() get past executor setup, into its read loop
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

        await _run_briefly()

        assert captured["max_workers"] == ingest_worker._MAX_CONCURRENCY


class _IngestRun:
    """`ingest_worker.run()` against a FakeRedis that yields when idle (the real read blocks), with the pipeline stubbed out."""

    def __init__(self, monkeypatch, client, process=None):
        self.client = client

        async def acknowledging_job(client, entry_id, fields):
            await ingest_worker.ack_and_delete(client, jobs.INGEST_REQUESTS_STREAM, jobs.INGEST_CONSUMER_GROUP, entry_id)

        async def no_reclaim(*args, **kwargs):
            return None

        monkeypatch.setattr(ingest_worker, "get_client", lambda: client)
        monkeypatch.setattr(ingest_worker, "process_job", process or acknowledging_job)
        monkeypatch.setattr(ingest_worker, "_reclaim_loop", no_reclaim)

    async def until(self, condition, timeout=5.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while not condition():
            assert asyncio.get_running_loop().time() < deadline, "timed out waiting for the worker"
            await asyncio.sleep(0.005)


class _IdleYieldingRedis(FakeRedis):
    def __init__(self):
        super().__init__()
        self.reads = []

    async def aclose(self):
        pass

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        self.reads.append(count)
        result = await super().xreadgroup(group, consumer, streams, count=count, block=block)
        if not result:
            await asyncio.sleep(0.01)
        return result


class TestAnIngestWorkerReadsOnlyWhatItCanStart:
    async def test_a_worker_with_no_free_slot_does_not_claim_the_next_job(self, monkeypatch):
        """Same reasoning as the agent worker's (PRODUCTION_REVIEW.md R05): a claimed entry's idle clock runs while it waits for a slot."""
        monkeypatch.setattr(ingest_worker, "_MAX_CONCURRENCY", 1)
        monkeypatch.setattr(ingest_worker, "_BLOCK_MS", 20)
        release_first = asyncio.Event()
        started = []

        async def process(client, entry_id, fields):
            started.append(entry_id)
            if len(started) == 1:
                await release_first.wait()
            await ingest_worker.ack_and_delete(client, jobs.INGEST_REQUESTS_STREAM, jobs.INGEST_CONSUMER_GROUP, entry_id)

        client = _IdleYieldingRedis()
        first = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-first")[1])
        second = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-second")[1])
        run = _IngestRun(monkeypatch, client, process)

        worker = asyncio.create_task(ingest_worker.run())
        await run.until(lambda: started == [first])
        await asyncio.sleep(0.15)

        assert second not in client._delivered

        release_first.set()
        await run.until(lambda: {first, second} <= set(client.acked))
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

    async def test_the_read_asks_for_the_free_slots_and_an_empty_read_gives_them_back(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "_MAX_CONCURRENCY", 3)
        client = _IdleYieldingRedis()
        run = _IngestRun(monkeypatch, client)

        worker = asyncio.create_task(ingest_worker.run())
        await run.until(lambda: len(client.reads) >= 5)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

        assert set(client.reads) == {3}


class _FlakyIngestReads(_IdleYieldingRedis):
    def __init__(self, failures=1):
        super().__init__()
        self.failures = failures

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        if self.failures:
            self.failures -= 1
            raise redis_module.ConnectionError("Connection closed by server.")
        return await super().xreadgroup(group, consumer, streams, count=count, block=block)


class TestARedisBlipDoesNotEndTheIngestWorker:
    async def test_a_redis_error_while_reading_the_queue_is_survived_and_counted(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        before = _count(metrics.agent_worker_queue_read_failed_total, queue="ingest")
        client = _FlakyIngestReads(failures=2)
        entry_id = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-blip")[1])
        run = _IngestRun(monkeypatch, client)

        worker = asyncio.create_task(ingest_worker.run())
        await run.until(lambda: entry_id in client.acked)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

        assert _count(metrics.agent_worker_queue_read_failed_total, queue="ingest") == before + 2

    async def test_a_worker_told_to_stop_during_the_backoff_ends_at_once(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "READ_BACKOFF_START_SECONDS", 60.0)
        client = _FlakyIngestReads(failures=10**6)
        run = _IngestRun(monkeypatch, client)
        worker = asyncio.create_task(ingest_worker.run())
        await run.until(lambda: client.failures < 10**6)

        os.kill(os.getpid(), signal.SIGTERM)

        await asyncio.wait_for(worker, 5)


class TestTheIngestWorkerProvesItIsAlive:
    async def test_both_loops_beat(self, monkeypatch):
        """The real read loop and the real reclaim loop, against a Redis with nothing in it."""
        beats = []
        monkeypatch.setattr(ingest_worker, "beat", lambda queue, loop: beats.append((queue, loop)))
        monkeypatch.setattr(ingest_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = _IdleYieldingRedis()
        monkeypatch.setattr(ingest_worker, "get_client", lambda: client)

        worker = asyncio.create_task(ingest_worker.run())
        deadline = asyncio.get_running_loop().time() + 5
        while not (len(client.reads) >= 4 and ("ingest", "reclaim") in beats):
            assert asyncio.get_running_loop().time() < deadline, "timed out waiting for the worker"
            await asyncio.sleep(0.005)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

        assert beats.count(("ingest", "read")) >= 4 and ("ingest", "reclaim") in beats


class TestAnAcknowledgedIngestJobLeavesTheStream:
    """Same as the agent worker's (PRODUCTION_REVIEW.md R04): `XACK` leaves the entry in the stream."""

    async def test_a_finished_job_is_gone_from_the_stream(self, monkeypatch):
        monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-bytes")
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")
        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", _async_ingest_text_returning(1))
        client = FakeRedis()
        entry_id = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-gone")[1])
        response = await client.xreadgroup(jobs.INGEST_CONSUMER_GROUP, ingest_worker.CONSUMER_NAME, {jobs.INGEST_REQUESTS_STREAM: ">"})

        await ingest_worker.process_job(client, entry_id, response[0][1][0][1])

        assert entry_id in client.acked
        assert client.streams[jobs.INGEST_REQUESTS_STREAM] == []

    async def test_a_reclaimed_job_that_is_dead_lettered_leaves_the_stream(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "MAX_AUTO_RECLAIM_RETRIES", 0)
        client = FakeRedis()
        entry_id = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-dead")[1])
        fields = client.streams[jobs.INGEST_REQUESTS_STREAM][0][1]

        await ingest_worker._handle_reclaimed_job(client, entry_id, fields)

        assert client.streams[jobs.INGEST_REQUESTS_STREAM] == []
        assert len(client.streams[dead_letter_stream_key(jobs.INGEST_REQUESTS_STREAM)]) == 1

    async def test_each_reclaim_pass_trims_the_stream_once_and_a_stopping_worker_leaves_the_group(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()

        stop = asyncio.Event()
        task = asyncio.create_task(ingest_worker._reclaim_loop(client, stop))
        await asyncio.sleep(0.06)
        stop.set()
        await asyncio.wait_for(task, 1)

        assert len(client.trims) >= 2 and {stream for stream, _minid in client.trims} == {jobs.INGEST_REQUESTS_STREAM}


class TestConcurrentDispatch:
    """run() no longer awaits process_job one job at a time — it acquires a semaphore slot, then
    asyncio.create_tasks _process_with_limit per entry (see run()'s own comments for why the semaphore is
    acquired BEFORE task creation, not inside it).
    """

    async def test_bounds_concurrency_and_actually_overlaps(self, monkeypatch):
        max_concurrency = 2
        num_jobs = 5
        current = 0
        peak = 0
        count_lock = threading.Lock()

        def slow_download(key):
            # object_store.download_bytes is sync and runs via
            # asyncio.to_thread inside process_job, i.e. on a REAL OS thread
            # from the default executor pool — plain threading primitives
            # (not asyncio ones, which aren't safe to share across the
            # separate thread asyncio.to_thread hands this to) are what
            # actually measure overlap here.
            nonlocal current, peak
            with count_lock:
                current += 1
                peak = max(peak, current)
            time.sleep(0.05)  # long enough for siblings to overlap, short enough for a fast test
            with count_lock:
                current -= 1
            return b"pdf-bytes"

        monkeypatch.setattr(minio_object_store, "download_bytes", slow_download)
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "text")
        monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", _async_ingest_text_returning(1))

        client = FakeRedis()
        semaphore = asyncio.Semaphore(max_concurrency)

        async def _dispatch_all():
            tasks = []
            for i in range(num_jobs):
                entry_id, fields = _entry(job_id=f"j{i}")
                await semaphore.acquire()
                task = asyncio.create_task(
                    ingest_worker._process_with_limit(client, entry_id, fields, semaphore)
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
            events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key(f"j{i}")]]
            assert events == [{"type": "started"}, {"type": "done", "chunks": 1}]


class TestHandleReclaimedJob:
    """`_handle_reclaimed_job` is what `_reclaim_loop` calls for every entry `streams.py::reclaim_stale_entries`
    finds abandoned by a dead worker.
    """

    async def test_republishes_the_job_instead_of_dead_lettering_by_default(self):
        client = FakeRedis()
        entry_id, fields = _entry(job_id="j9", filename="report.pdf")
        before = _count(
            ingest_worker.metrics.agent_worker_job_reclaimed_total, queue="ingest", outcome="retried"
        )

        await ingest_worker._handle_reclaimed_job(client, entry_id, fields)

        # No error surfaced, nothing dead-lettered — the caller listening on
        # j9's results stream stays blocked, transparently waiting for the
        # retry's own real outcome instead.
        assert jobs.ingest_results_stream_key("j9") not in client.streams
        assert dead_letter_stream_key(jobs.INGEST_REQUESTS_STREAM) not in client.streams
        assert client.acked == [entry_id]

        republished = client.streams[jobs.INGEST_REQUESTS_STREAM]
        assert len(republished) == 1
        new_payload = json.loads(republished[0][1]["payload"])
        assert new_payload["job_id"] == "j9"
        assert new_payload["_reclaim_attempts"] == 1
        assert (
            _count(ingest_worker.metrics.agent_worker_job_reclaimed_total, queue="ingest", outcome="retried")
            == before + 1
        )

    async def test_dead_letters_once_retries_are_exhausted(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "MAX_AUTO_RECLAIM_RETRIES", 1)
        client = FakeRedis()
        entry_id, fields = _entry(job_id="j11", filename="report.pdf")
        payload = json.loads(fields["payload"])
        payload["_reclaim_attempts"] = 1  # already retried once
        fields = {"payload": json.dumps(payload)}

        await ingest_worker._handle_reclaimed_job(client, entry_id, fields)

        events = [json.loads(f["payload"]) for _, f in client.streams[jobs.ingest_results_stream_key("j11")]]
        assert len(events) == 1
        assert events[0]["type"] == "error"

        dead = client.streams[dead_letter_stream_key(jobs.INGEST_REQUESTS_STREAM)]
        assert len(dead) == 1
        assert dead[0][1]["original_entry_id"] == entry_id
        assert json.loads(dead[0][1]["payload"])["job_id"] == "j11"
        assert client.acked == [entry_id]

    async def test_an_unreadable_payload_still_acks_and_dead_letters_without_raising(self):
        client = FakeRedis()
        entry_id = "9-0"
        fields = {"payload": "not valid json"}

        await ingest_worker._handle_reclaimed_job(client, entry_id, fields)  # must not raise

        assert client.acked == [entry_id]
        dead = client.streams[dead_letter_stream_key(jobs.INGEST_REQUESTS_STREAM)]
        assert len(dead) == 1


class TestReclaimLoop:
    async def test_reclaims_and_republishes_an_abandoned_entry_then_stops_when_signalled(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        _, fields = _entry(job_id="j10")
        # Via xadd + xreadgroup (not a direct `client.streams[...] = ...`
        # splice) so the entry gets a real, distinct id from FakeRedis's own
        # counter — this test's own retry republishes a second entry onto
        # the same stream, and a collision with `entry_id` would make the
        # two indistinguishable (same reasoning as agent_worker.py's own
        # equivalent test).
        entry_id = await client.xadd(jobs.INGEST_REQUESTS_STREAM, fields)
        await client.xreadgroup("some-other-group", "dead-consumer", {jobs.INGEST_REQUESTS_STREAM: ">"})
        client._delivered[entry_id] = 999_999_999  # already long abandoned

        stop_event = asyncio.Event()
        task = asyncio.create_task(ingest_worker._reclaim_loop(client, stop_event))
        await asyncio.sleep(0.05)  # let at least one pass run
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert entry_id in client.acked
        assert jobs.ingest_results_stream_key("j10") not in client.streams  # no error surfaced
        republished = [
            f for eid, f in client.streams[jobs.INGEST_REQUESTS_STREAM] if eid != entry_id
        ]
        assert len(republished) == 1
        assert json.loads(republished[0]["payload"])["job_id"] == "j10"

    async def test_a_redis_error_during_a_pass_does_not_kill_the_loop(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "WORKER_RECLAIM_INTERVAL_SECONDS", 0.01)
        client = FakeRedis()
        calls = []

        async def flaky_reclaim(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("redis blip")
            return []

        monkeypatch.setattr(ingest_worker, "reclaim_stale_entries", flaky_reclaim)

        stop_event = asyncio.Event()
        task = asyncio.create_task(ingest_worker._reclaim_loop(client, stop_event))
        await asyncio.sleep(0.05)
        stop_event.set()
        await asyncio.wait_for(task, timeout=1)

        assert len(calls) >= 2  # survived the first pass's failure and ran again


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1700000000.5, 1700000000.5), (1700000000, 1700000000.0), (None, None), ("1700000000", None), (True, None), ([], None)],
)
def test_the_queue_time_is_a_number_or_nothing(value, expected):
    assert ingest_worker._queued_at({"enqueued_at": value} if value is not None else {}) == expected


class _LosesItsGroup(_IdleYieldingRedis):
    """The group is deleted under the worker once (a flush, a Redis that restarted with no data); a read of a stream with no group raises what the server raises."""

    def __init__(self):
        super().__init__()
        self.lost = False
        self.created = 0

    async def xgroup_create(self, stream, group, id="0", mkstream=False):
        self.created += 1
        await super().xgroup_create(stream, group, id=id, mkstream=mkstream)

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        if not self.lost:
            self.lost = True
            self.groups.clear()
        for stream in streams:
            if group not in self.groups.get(stream, set()):
                raise redis_module.ResponseError(f"NOGROUP No such key '{stream}' or consumer group '{group}' in XREADGROUP with GROUP option")
        return await super().xreadgroup(group, consumer, streams, count=count, block=block)


class TestALostConsumerGroupIsMadeAgainByTheIngestWorker:
    """The same flush ended every ingest worker too (docs/ENGINEERING_PATTERNS.md, pattern 43)."""

    async def test_the_worker_makes_its_group_again_counts_it_and_runs_the_job_that_waited(self, monkeypatch):
        monkeypatch.setattr(ingest_worker, "READ_BACKOFF_START_SECONDS", 0.001)
        before = _count(metrics.agent_worker_queue_group_missing_total, queue="ingest")
        client = _LosesItsGroup()
        entry_id = await client.xadd(jobs.INGEST_REQUESTS_STREAM, _entry(job_id="j-lost")[1])
        run = _IngestRun(monkeypatch, client)

        worker = asyncio.create_task(ingest_worker.run())
        await run.until(lambda: entry_id in client.acked)
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(worker, 10)

        assert _count(metrics.agent_worker_queue_group_missing_total, queue="ingest") == before + 1
        assert client.created == 2, "once at start, once after the loss"

    async def test_a_command_redis_rejects_still_ends_the_process(self, monkeypatch):
        class _Rejects(_IdleYieldingRedis):
            async def xreadgroup(self, *a, **kw):
                raise redis_module.ResponseError("WRONGTYPE Operation against a key holding the wrong kind of value")

        _IngestRun(monkeypatch, _Rejects())

        with pytest.raises(redis_module.ResponseError):
            await asyncio.wait_for(ingest_worker.run(), 5)
