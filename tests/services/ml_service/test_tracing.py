"""The ML service's spans: inside a caller's sampled trace only, naming the route and how much work, never a text (ml_service/tracing.py)."""
import json

import pytest
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from ml_service import tracing
from ml_service.app import create_app
from tests.services.ml_service.test_rerank_guard_contract import (
    _guard_loader,
    _rerank_loader,
    _settings,
)

CALLER = "0af7651916cd43dd8448eb211c80319c"


def _traceparent(flags: str = "01") -> dict[str, str]:
    return {"traceparent": f"00-{CALLER}-b7ad6b7169203331-{flags}"}


@pytest.fixture
def served():
    memory = InMemorySpanExporter()
    provider = TracerProvider(sampler=tracing.sampler())
    provider.add_span_processor(SimpleSpanProcessor(memory))
    app = create_app(_settings(), specs=[], loaders={"rerank": _rerank_loader, "prompt-guard": _guard_loader}, tracer_provider=provider)
    with TestClient(app) as client:
        yield client, memory


def test_a_rerank_is_a_span_of_the_callers_trace_with_its_size_and_none_of_its_text(served):
    client, memory = served
    response = client.post("/rerank", json={"query": "a private question", "texts": ["a private passage", "another"]}, headers=_traceparent())
    assert response.status_code == 200

    (span,) = memory.get_finished_spans()
    assert span.name == "POST /rerank"
    assert trace.format_trace_id(span.context.trace_id) == CALLER and trace.format_span_id(span.parent.span_id) == "b7ad6b7169203331"
    assert dict(span.attributes) == {"ml.items": 2, "http.route": "/rerank", "http.request.method": "POST", "http.response.status_code": 200}
    assert "private" not in json.dumps([span.name, dict(span.attributes), [str(e.attributes) for e in span.events]])


@pytest.mark.parametrize("headers", [{}, _traceparent("00")])
def test_a_request_outside_a_sampled_trace_makes_no_span(served, headers):
    client, memory = served
    client.get("/health", headers=headers)
    client.post("/rerank", json={"query": "q", "texts": ["a"]}, headers=headers)
    assert memory.get_finished_spans() == ()


def test_with_no_collector_named_nothing_is_added():
    app = create_app(_settings(), specs=[], loaders={"rerank": _rerank_loader, "prompt-guard": _guard_loader})
    assert not [m for m in app.user_middleware if m.cls is tracing.TracingMiddleware]
