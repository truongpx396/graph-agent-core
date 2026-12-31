"""What the reading and the pages run on, in memory: search over a fake writer's points, embeddings that cost nothing, and a scripted model."""
import json
from types import SimpleNamespace

import pytest

from app.adapters.outbound.embeddings import embeddings
from app.knowledge import reading
from app.ports.outbound.retrieval import document_index, document_writer
from tests.fakes.documents import InMemoryDocumentWriter


@pytest.fixture
def search(monkeypatch):
    async def embed_documents(texts):
        return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(embeddings, "embed_documents", embed_documents)
    monkeypatch.setattr(embeddings, "embed_sparse_batch", lambda texts: [([1], [0.5]) for _ in texts])
    writer = InMemoryDocumentWriter()
    with document_writer.overriding(writer), document_index.overriding(writer):
        yield writer


@pytest.fixture
def model(monkeypatch):
    """Answers each call with the next scripted answer (a dict is sent as JSON, an exception is raised) and keeps what it was asked."""
    asked: list[SimpleNamespace] = []
    script: list = []

    async def invoke(llm, messages, *, config, kind, model_alias, read_timeout_seconds):
        asked.append(SimpleNamespace(system=messages[0].content, human=messages[1].content, ctx=config["configurable"]["ctx"], kind=kind, llm=llm))
        answer = script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(response=SimpleNamespace(content=json.dumps(answer) if isinstance(answer, dict) else answer))

    async def allowed(ctx):
        return None

    monkeypatch.setattr(reading.metering, "metered_invoke", invoke)
    monkeypatch.setattr(reading, "make_llm", lambda tools, model: SimpleNamespace(tools=tools, model=model))
    monkeypatch.setattr(reading.runtime_module, "allowance_refusal", allowed)
    return SimpleNamespace(asked=asked, script=script)
