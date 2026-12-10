"""`POST /ingest/upload` takes the domains a document is for (docs/ACCESS_PATTERNS.md 171).

The tag is what lets a customer-facing domain read a page, so it is validated before anything is read (a typo would hide a page where it was meant to be found) and it travels
with the job to the worker, which writes it on every chunk. Left out, the document is untagged: the team's alone."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import ingest as ingest_router
from app.adapters.outbound.minio import object_store as minio_object_store
from app.adapters.outbound.redis import ingest_queue
from app.core.config import settings
from app.ports.outbound import jobs
from tests.adapters.outbound.redis.test_queue import FakeRedis

EDITOR = {"tenant": "acme", "principal": "ada", "claims": {"roles": ["kb-editor"]}}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "knowledge_editor_roles", "kb-editor")
    stored: list[str] = []
    monkeypatch.setattr(minio_object_store, "upload_bytes", lambda key, data, content_type: stored.append(key))
    redis = FakeRedis()
    monkeypatch.setattr(ingest_queue, "get_client", lambda: redis)
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: EDITOR

    def upload(**form):
        response = TestClient(app, raise_server_exceptions=False).post("/ingest/upload", files=[("files", ("a.pdf", b"a", "application/pdf"))], data=form)
        jobs_queued = [json.loads(f["payload"]) for _, f in redis.streams.get(jobs.INGEST_REQUESTS_STREAM, [])]
        return response, jobs_queued, stored

    return upload


def test_the_tags_travel_with_the_job_sorted_and_once_each(api):
    response, queued, _ = api(domains="support-public, support,support-public")

    assert response.status_code == 200
    assert [job["domains"] for job in queued] == [["support", "support-public"]]


def test_no_tags_is_an_untagged_document(api):
    response, queued, _ = api()

    assert response.status_code == 200
    assert [job["domains"] for job in queued] == [None]


def test_a_name_no_domain_has_is_refused_before_anything_is_stored_or_queued(api):
    response, queued, stored = api(domains="support-publik")

    assert response.status_code == 422
    assert "support-publik" in response.json()["detail"] and "support-public" in response.json()["detail"]
    assert queued == [] and stored == []


def test_the_topic_is_unchanged_beside_the_tags(api):
    _, queued, _ = api(topic="company", domains="support")

    assert [(job["topic"], job["domains"]) for job in queued] == [("company", ["support"])]
