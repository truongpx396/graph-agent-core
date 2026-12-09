"""`POST /ingest/upload` and `DELETE /ingest/documents` need a knowledge-base editor (docs/ACCESS_PATTERNS.md 169).

Before: any person of the tenant could add a document the agents then quote as company policy, or delete one. Now the caller's verified roles must include one named in
`KNOWLEDGE_EDITOR_ROLES`, and a refused caller costs nothing: no object is stored, no job is queued, no chunk is deleted. The identity is installed through the dependency
(identity mode, as in production) so the test chooses the roles, which a header never can."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import ingest as ingest_router
from app.adapters.outbound.minio import object_store as minio_object_store
from app.adapters.outbound.redis import ingest_queue
from app.core import metrics
from app.core.config import settings
from app.core.knowledge_access import KNOWLEDGE_EDITOR_ONLY
from app.ports.outbound import jobs
from app.ports.outbound.retrieval import document_writer
from app.ports.outbound.storage import object_store
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.fakes.documents import InMemoryDocumentWriter, InMemoryObjectStore

PDF = "application/pdf"
JOB = "a" * 32
EDITOR = {"tenant": "acme", "principal": "ada", "claims": {"roles": ["kb-editor"]}}
CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": []}}
APPROVER = {"tenant": "acme", "principal": "maya", "claims": {"roles": ["support-approver"]}}


@pytest.fixture
def caller(monkeypatch):
    """Identity mode with `kb-editor` named, and a handle to say who is calling."""
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "knowledge_editor_roles", "kb-editor")
    who = {"ctx": CUSTOMER}
    app = FastAPI()
    app.include_router(ingest_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: who["ctx"]
    who["client"] = TestClient(app, raise_server_exceptions=False)
    return who


@pytest.fixture
def uploads(monkeypatch):
    """What an upload would have written: objects stored and jobs queued."""
    stored: list[str] = []
    monkeypatch.setattr(minio_object_store, "upload_bytes", lambda key, data, content_type: stored.append(key))
    redis = FakeRedis()
    monkeypatch.setattr(ingest_queue, "get_client", lambda: redis)
    queued = lambda: [json.loads(f["payload"]) for _, f in redis.streams.get(jobs.INGEST_REQUESTS_STREAM, [])]  # noqa: E731 - a one-line reader of the fake stream
    return stored, queued


@pytest.fixture
def rejected(monkeypatch):
    """The `reason` of every upload the API counted as rejected (the instrument is an OpenTelemetry counter, which has no value to read back)."""
    seen: list[str] = []

    class _Counter:
        def labels(self, **labels):
            return type("Bound", (), {"inc": lambda _self, amount=1: seen.append(labels["reason"])})()

    monkeypatch.setattr(metrics, "agent_upload_rejected_total", _Counter())
    return seen


@pytest.fixture
def documents():
    writer = InMemoryDocumentWriter()
    writer.points["mine"] = {"tenant": "acme", "source": "upload:handbook.pdf", "kind": "document", "text": "t"}
    store = InMemoryObjectStore([f"acme/{JOB}-handbook.pdf"])
    with document_writer.overriding(writer), object_store.overriding(store):
        yield writer, store


def upload(who):
    return who["client"].post("/ingest/upload", files=[("files", ("a.pdf", b"a", PDF))])


def delete(who):
    return who["client"].request("DELETE", "/ingest/documents", json={"filename": "handbook.pdf"})


def test_a_person_with_no_editor_role_cannot_upload_and_nothing_is_stored_or_queued(caller, uploads, rejected):
    stored, queued = uploads

    response = upload(caller)

    assert response.status_code == 403 and response.json() == {"detail": KNOWLEDGE_EDITOR_ONLY}
    assert stored == [] and queued() == []
    assert rejected == ["not_an_editor"]


def test_a_person_with_no_editor_role_cannot_delete_and_the_document_stays(caller, documents):
    writer, store = documents

    response = delete(caller)

    assert response.status_code == 403 and response.json() == {"detail": KNOWLEDGE_EDITOR_ONLY}
    assert "mine" in writer.points and f"acme/{JOB}-handbook.pdf" in store.objects and writer.deletes == []


def test_a_team_role_is_not_an_editor_role(caller, uploads, documents):
    caller["ctx"] = APPROVER
    stored, queued = uploads
    writer, _ = documents

    assert upload(caller).status_code == 403 and delete(caller).status_code == 403
    assert stored == [] and queued() == [] and "mine" in writer.points


def test_an_editor_uploads_and_the_job_is_queued(caller, uploads):
    caller["ctx"] = EDITOR
    stored, queued = uploads

    response = upload(caller)

    assert response.status_code == 200 and response.json()[0]["error"] is None
    assert len(stored) == 1 and stored[0].startswith("acme/") and [job["job_id"] for job in queued()] == [response.json()[0]["job_id"]]


def test_an_editor_deletes_a_document(caller, documents):
    caller["ctx"] = EDITOR
    writer, store = documents

    response = delete(caller)

    assert response.status_code == 200 and response.json()["chunks_removed"] == 1
    assert "mine" not in writer.points and not store.objects


def test_with_no_role_named_not_even_a_person_holding_kb_editor_may(caller, monkeypatch, uploads, documents):
    monkeypatch.setattr(settings, "knowledge_editor_roles", "")
    caller["ctx"] = EDITOR
    stored, _ = uploads
    writer, _ = documents

    assert upload(caller).status_code == 403 and delete(caller).status_code == 403
    assert stored == [] and "mine" in writer.points


def test_following_an_upload_is_not_gated_because_it_changes_nothing(caller):
    """`GET /ingest/stream/{job_id}` only relays a job's progress, and a job id is unguessable and only ever given to the person who queued it."""
    response = caller["client"].get("/ingest/stream/" + JOB)

    assert response.status_code != 403
