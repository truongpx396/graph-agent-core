"""What the ingest worker does for the knowledge pages (specs/039, RETRIEVAL_AND_MODEL_PATTERNS.md 224): hands over what it ingested, and reads beside the uploads, never in their way."""
import asyncio
import json

import pytest

from app.adapters.inbound.workers import ingest_worker
from app.adapters.outbound.minio import object_store
from app.core import metrics
from app.core.config import settings
from app.ports.outbound.retrieval import document_writer
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.conftest import metric_value
from tests.fakes.documents import InMemoryDocumentWriter
from tests.knowledge.store_cases import _travel_page

TEXT = "Hotels are capped at 220 dollars a night. Flights must be booked 14 days ahead. Meals are capped at 60 dollars a day."


@pytest.fixture(autouse=True)
def upload_of(monkeypatch):
    """Runs the job of one upload and returns the last event its page was sent."""
    published = []

    async def ingest_text(*args, **kwargs):
        return 1

    async def publish_result(client, job_id, event):
        published.append(event)

    monkeypatch.setattr(object_store, "download_bytes", lambda key: b"x")
    monkeypatch.setattr(ingest_worker.ingestor, "ingest_text", ingest_text)
    monkeypatch.setattr(ingest_worker, "publish_result", publish_result)

    async def run(text=TEXT, *, domains=None, job_id="j1", queued_at=1_800_000_000.0):
        monkeypatch.setitem(ingest_worker.EXTRACTORS_BY_SUFFIX, ".pdf", lambda data: text)
        payload = {"job_id": job_id, "object_key": "k", "filename": "travel.pdf", "ctx": {"tenant": "acme", "principal": "ana", "claims": {}}, "domains": domains, "enqueued_at": queued_at}
        await ingest_worker.process_job(FakeRedis(), "0-1", {"payload": json.dumps(payload)})
        return published[-1]

    with document_writer.overriding(InMemoryDocumentWriter()):
        yield run


async def test_nothing_is_kept_of_an_upload_unless_the_operator_named_a_domain_that_uses_it(upload_of, knowledge, monkeypatch):
    await upload_of()
    monkeypatch.setattr(settings, "knowledge_page_domains", "support")
    await upload_of(domains=["sales"])
    assert knowledge.docs == {}

    assert (await upload_of(domains=["support"], job_id="j2"))["type"] == "done"
    [doc] = await knowledge.documents("acme", 10)
    assert (doc.id, doc.title, doc.source, doc.domains, doc.uploaded_by, doc.status) == ("j2", "travel", "upload:travel.pdf", ("support",), "ana", "waiting")
    assert doc.queued_at.timestamp() == 1_800_000_000.0, "the order of two uploads is the order they were sent in"


async def test_a_document_that_is_no_longer_read_leaves_the_pages(upload_of, knowledge, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_page_domains", "support")
    _, hotel, *_ = await _travel_page(knowledge, "acme")

    await upload_of(domains=["sales"])

    assert await knowledge.facts("acme") == [] and (await knowledge.page("acme", hotel.page_id)).published_version is None


async def test_an_upload_succeeds_when_the_pages_cannot_be_told_and_that_is_counted(upload_of, knowledge, monkeypatch):
    async def down(*args, **kwargs):
        raise ConnectionError("the database is down")

    monkeypatch.setattr(settings, "knowledge_page_domains", "ecorp")
    monkeypatch.setattr(knowledge, "register_document", down)
    before = metric_value(metrics.agent_knowledge_reading_total, outcome="not_registered")

    assert (await upload_of())["type"] == "done"
    assert metric_value(metrics.agent_knowledge_reading_total, outcome="not_registered") == before + 1


async def test_the_loop_reads_what_waits_without_pausing_repairs_when_nothing_is_read_and_outlives_a_failure(monkeypatch):
    stop, passes = asyncio.Event(), []

    async def repair():
        passes.append("repair")
        if len(passes) == 1:
            raise ConnectionError("the database is down")

    async def read_next():
        passes.append("read")
        if passes.count("read") == 3:
            stop.set()
        return True

    monkeypatch.setattr(ingest_worker, "PAGES_IDLE_SECONDS", 0.001)
    monkeypatch.setattr(ingest_worker.pages, "repair_index", repair)
    monkeypatch.setattr(ingest_worker.reading, "read_next", read_next)
    monkeypatch.setattr(settings, "knowledge_page_domains", "ecorp")
    await asyncio.wait_for(ingest_worker._pages_loop(stop), 2)
    assert passes == ["repair", "repair", "read", "repair", "read", "repair", "read"]

    monkeypatch.setattr(settings, "knowledge_page_domains", "")
    stop.clear()
    passes[:] = ["earlier"]
    task = asyncio.create_task(ingest_worker._pages_loop(stop))
    while passes.count("repair") < 2:
        await asyncio.sleep(0)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert "read" not in passes, "turned off, it asks no model and still finishes a page's copy"
