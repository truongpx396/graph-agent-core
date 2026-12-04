"""What an ingest job writes to the log, as the process writes it (through the production formatter): the ids of the job on every line, and enough on the
lines to say which file, where the time went and how it ended. The job's results stream expires and the dashboards read these lines, so a 30 s job
that logged only "started" and "finished" left nobody able to say what it had done (RUNTIME_PATTERNS.md 112). The job's span carries the same ids (113)."""
import json
import time

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.adapters.inbound.workers import ingest_worker
from app.adapters.outbound.minio import object_store as minio_object_store
from app.core import spans
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.fakes.json_logs import json_logs

CTX = {"tenant": "ecorp", "principal": "p1", "claims": {}}
JOB_IDS = {"request_id": "j1", "job_id": "j1", "tenant": "ecorp", "principal": "p1"}  # a job queued before the upload's request id was sent has only its own


def _fields(*, filename="report.pdf", **extra):
    payload = {"job_id": "j1", "object_key": "ecorp/j1-report.pdf", "filename": filename, "content_type": "application/pdf", "ctx": CTX, "topic": None, **extra}
    return {"payload": json.dumps(payload)}


@pytest.fixture
def tracer(monkeypatch):
    monkeypatch.setattr(spans, "_tracer", TracerProvider().get_tracer("test"))


@pytest.fixture
def finished(monkeypatch):
    """The spans that end during the test, from a tracer of ours (nothing global is touched)."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(spans, "_tracer", provider.get_tracer("test"))
    return exporter.get_finished_spans


@pytest.fixture
def pipeline(monkeypatch):
    """A job that reaches the end: 7 bytes downloaded, 23 characters extracted, 3 chunks written."""
    monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"pdf-xyz")
    monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: "Refund policy: 30 days.")

    async def ingest_text(*args, **kwargs):
        return 3

    monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", ingest_text)


def _named(lines, message):
    (line,) = [line for line in lines if line["message"] == message]
    return line


async def test_every_line_of_a_job_carries_its_ids_and_the_trace(tracer, pipeline):
    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields())

    job_lines = [line for line in lines() if line["logger"] == ingest_worker.logger.name]
    assert [line["message"] for line in job_lines] == [
        "ingest_job_started",
        "ingest_file_downloaded",
        "ingest_text_extracted",
        "ingest_job_finished",
    ]
    for line in job_lines:
        assert {name: line[name] for name in JOB_IDS} == JOB_IDS
        assert line["trace_id"] and line["span_id"]
    assert len({line["trace_id"] for line in job_lines}) == 1


async def test_a_job_logs_the_request_id_of_the_upload_and_keeps_its_own_job_id(pipeline):
    """Several files of one upload are several jobs: the id the client was given finds them all, `job_id` tells them apart."""
    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields(request_id="req-upload"))

    job_lines = [line for line in lines() if line["logger"] == ingest_worker.logger.name]
    assert job_lines and {(line["request_id"], line["job_id"]) for line in job_lines} == {("req-upload", "j1")}


async def test_the_job_logs_in_the_trace_of_the_upload_that_queued_it(tracer, pipeline):
    """`trace_id` is how the API's `ingest_job_queued` line and the worker's lines are one search."""
    with spans.span("upload"):
        upload_trace = spans.current_ids()["trace_id"]
        carried = spans.carrier()

    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields(**{spans.CARRIER_KEY: carried}))

    assert {line["trace_id"] for line in lines() if line["logger"] == ingest_worker.logger.name} == {upload_trace}


async def test_the_job_span_carries_the_request_id_of_the_upload_and_its_own_job_id(finished, pipeline):
    """A search of the trace store by the id the client was given finds the worker's span as well as the API's: before, only the API's span had it."""
    await ingest_worker.process_job(FakeRedis(), "0-1", _fields(request_id="req-upload"))

    (job,) = [span for span in finished() if span.name == "ingest_job"]
    assert (job.attributes["agent.request_id"], job.attributes["agent.job_id"], job.attributes["agent.tenant"]) == ("req-upload", "j1", "ecorp")


async def test_the_span_of_a_job_queued_before_the_request_id_was_sent_names_its_own_id_as_its_lines_do(finished, pipeline):
    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields())

    (job,) = [span for span in finished() if span.name == "ingest_job"]
    assert job.attributes["agent.request_id"] == _named(lines(), "ingest_job_started")["request_id"] == "j1"


async def test_the_lines_say_which_file_how_big_and_how_it_ended(pipeline):
    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields(enqueued_at=time.time() - 2))

    logged = lines()
    started = _named(logged, "ingest_job_started")
    assert started["upload_filename"] == "report.pdf"
    assert started["reclaim_attempts"] == 0
    assert 2000 <= started["queue_wait_ms"] < 10_000
    assert _named(logged, "ingest_file_downloaded")["bytes"] == 7
    extracted = _named(logged, "ingest_text_extracted")
    assert (extracted["file_type"], extracted["characters"]) == (".pdf", len("Refund policy: 30 days."))
    finished = _named(logged, "ingest_job_finished")
    assert (finished["outcome"], finished["chunks"]) == ("done", 3)


async def test_a_job_queued_before_the_time_was_recorded_has_no_queue_wait(pipeline):
    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields())

    assert "queue_wait_ms" not in _named(lines(), "ingest_job_started")


async def test_a_failed_job_says_where_it_failed_and_does_not_finish_as_if_it_had_worked(monkeypatch):
    monkeypatch.setattr(minio_object_store, "download_bytes", lambda key: b"not a pdf")

    def broken_extractor(data):
        raise ingest_worker.ExtractionFailedError("the file is corrupt")

    monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", broken_extractor)

    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields())

    logged = lines()
    failed = _named(logged, "ingest_worker_job_failed")
    assert (failed["stage"], failed["upload_filename"], failed["error"]) == ("extract", "report.pdf", "the file is corrupt")
    assert {name: failed[name] for name in JOB_IDS} == JOB_IDS
    finished = _named(logged, "ingest_job_finished")
    assert finished["outcome"] == "failed"
    assert "chunks" not in finished


async def test_an_unsupported_file_type_fails_before_anything_is_downloaded(monkeypatch):
    def downloaded(key):
        raise AssertionError("an unsupported file must not be fetched")

    monkeypatch.setattr(minio_object_store, "download_bytes", downloaded)

    with json_logs() as lines:
        await ingest_worker.process_job(FakeRedis(), "0-1", _fields(filename="notes.xyz"))

    assert _named(lines(), "ingest_worker_job_failed")["stage"] == "start"
    assert _named(lines(), "ingest_job_finished")["outcome"] == "failed"
