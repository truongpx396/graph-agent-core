"""The upload's `X-Request-Id` reaches the worker (RUNTIME_PATTERNS.md 112). One upload request can queue several files, so the id the client was given
is on every job as `request_id` and each file keeps its own `job_id`: searching the id from the browser's network tab finds the API's lines and every file's
lines in the worker, and searching a job id still finds that file's."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.api.request_log import RequestLogMiddleware
from app.adapters.inbound.api.routers import ingest as ingest_router
from app.adapters.outbound.minio import object_store as minio_object_store
from app.adapters.outbound.redis import ingest_queue
from app.core.config import settings
from app.ports.outbound import jobs
from tests.adapters.outbound.redis.test_queue import FakeRedis

HEADERS = {"X-Tenant-Id": "acme", "X-Principal-Id": "ada", "X-Domain": "support"}
PDF = "application/pdf"


@pytest.fixture
def stream(monkeypatch):
    """The jobs the API put on the ingest stream, decoded."""
    monkeypatch.setattr(settings, "auth_mode", "headers")
    monkeypatch.setattr(minio_object_store, "upload_bytes", lambda key, data, content_type: None)
    redis = FakeRedis()
    monkeypatch.setattr(ingest_queue, "get_client", lambda: redis)
    return lambda: [json.loads(fields["payload"]) for _, fields in redis.streams.get(jobs.INGEST_REQUESTS_STREAM, [])]


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(RequestLogMiddleware)
    app.include_router(ingest_router.router)
    return TestClient(app, raise_server_exceptions=False)


def test_every_file_of_one_upload_is_queued_under_the_request_id_the_client_was_given(client, stream):
    response = client.post(
        "/ingest/upload", headers=HEADERS, files=[("files", ("a.pdf", b"a", PDF)), ("files", ("b.pdf", b"b", PDF))]
    )

    assert response.status_code == 200
    jobs_queued = stream()
    assert [job["request_id"] for job in jobs_queued] == [response.headers["X-Request-Id"]] * 2
    assert len({job["job_id"] for job in jobs_queued}) == 2, "each file keeps its own id"
    assert [job["job_id"] for job in jobs_queued] == [result["job_id"] for result in response.json()]


def test_two_uploads_are_two_request_ids(client, stream):
    first = client.post("/ingest/upload", headers=HEADERS, files=[("files", ("a.pdf", b"a", PDF))])
    second = client.post("/ingest/upload", headers=HEADERS, files=[("files", ("b.pdf", b"b", PDF))])

    assert [job["request_id"] for job in stream()] == [first.headers["X-Request-Id"], second.headers["X-Request-Id"]]
    assert first.headers["X-Request-Id"] != second.headers["X-Request-Id"]
