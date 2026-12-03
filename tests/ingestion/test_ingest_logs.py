"""The stage lines of `ingest_text`: where a document's time went (chunking, embedding, the write), as counts and milliseconds. A 30 s ingest logged nothing
between the worker's "started" and "finished", so a slow embedding model and a slow Qdrant looked the same (RUNTIME_PATTERNS.md 112)."""
import json

import pytest

from app.adapters.outbound.embeddings import embeddings
from app.ingestion import ingestor
from app.ports.outbound.retrieval import document_writer
from tests.conftest import TEST_CTX
from tests.fakes.documents import InMemoryDocumentWriter
from tests.fakes.json_logs import json_logs

TEXT = "\n\n".join(f"paragraph {n}. " + f"detail {n} " * 40 for n in range(12))


@pytest.fixture(autouse=True)
def writer(monkeypatch):
    async def embed_documents(texts):
        return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(embeddings, "embed_documents", embed_documents)
    monkeypatch.setattr(embeddings, "embed_sparse_batch", lambda texts: [([1], [0.5]) for _ in texts])
    with document_writer.overriding(InMemoryDocumentWriter()) as fake:
        yield fake


def _stage_lines(lines):
    return {line["message"]: line for line in lines if line["logger"] == ingestor.logger.name and line["message"].startswith("ingest_")}


async def test_an_ingest_says_how_many_chunks_and_how_long_each_stage_took(writer):
    with json_logs() as lines:
        written = await ingestor.ingest_text(TEXT, title="Handbook", ctx=TEST_CTX, source="upload:handbook.md")

    stages = _stage_lines(lines())
    assert list(stages) == ["ingest_chunked", "ingest_embedded", "ingest_stored"], "in the order the work happens"
    assert stages["ingest_chunked"]["chunks"] == written == stages["ingest_embedded"]["chunks"] == stages["ingest_stored"]["points"]
    assert stages["ingest_chunked"]["parents"] >= 1
    assert stages["ingest_embedded"]["sparse"] is True
    assert all(isinstance(stages[name]["duration_ms"], int) for name in ("ingest_embedded", "ingest_stored"))


async def test_a_dense_only_ingest_says_the_sparse_leg_was_lost(monkeypatch):
    def broken(texts):
        raise RuntimeError("onnx is down")

    monkeypatch.setattr(embeddings, "embed_sparse_batch", broken)

    with json_logs() as lines:
        await ingestor.ingest_text(TEXT, title="Handbook", ctx=TEST_CTX, source="upload:handbook.md")

    assert _stage_lines(lines())["ingest_embedded"]["sparse"] is False


async def test_the_stage_lines_never_carry_the_source_whose_url_may_hold_a_token():
    with json_logs() as lines:
        await ingestor.ingest_text(TEXT, title="Handbook", ctx=TEST_CTX, source="url:https://docs.test/p?token=hunter2", source_url="https://docs.test/p")

    assert "hunter2" not in json.dumps(lines()) and "docs.test" not in json.dumps(_stage_lines(lines()))


async def test_blank_text_logs_no_stage_because_no_stage_ran():
    with json_logs() as lines:
        assert await ingestor.ingest_text("   ", title="T", ctx=TEST_CTX) == 0

    assert _stage_lines(lines()) == {}
