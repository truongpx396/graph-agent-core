"""The two halves together, over a real socket: the app's own rerank client, instrumented as it runs, calls the served ML app, and the ML
service's span is a child of the app's call in one trace (app/platform/client_spans.py sends the context to the ML service alone)."""
import socket
import threading
import time

import uvicorn
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.adapters.outbound.embeddings import embeddings
from app.adapters.outbound.mlservice.http import close_ml_client
from app.core import spans
from app.platform import client_spans
from ml_service import tracing
from ml_service.app import create_app
from tests.services.ml_service.test_rerank_guard_contract import (
    _guard_loader,
    _rerank_loader,
    _settings,
)


def _provider(memory: InMemorySpanExporter, **options) -> TracerProvider:
    provider = TracerProvider(**options)
    provider.add_span_processor(SimpleSpanProcessor(memory))
    return provider


async def test_the_ml_services_span_is_a_child_of_the_apps_call_to_it(monkeypatch):
    app_side, ml_side = InMemorySpanExporter(), InMemorySpanExporter()
    served = create_app(
        _settings(), specs=[], loaders={"rerank": _rerank_loader, "prompt-guard": _guard_loader},
        tracer_provider=_provider(ml_side, sampler=tracing.sampler()),
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(served, log_config=None))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    provider = _provider(app_side)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(embeddings, "ML_SERVICE_URL", url)
    monkeypatch.setattr(client_spans.settings, "ml_service_url", url)
    monkeypatch.setattr(spans, "_tracer", provider.get_tracer(client_spans.OUR_SCOPE))
    client_spans.instrument(provider, client_spans.known_services())
    try:
        deadline = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < deadline, "the ML app did not start"
            time.sleep(0.02)
        with spans.span("job"):
            assert await embeddings.rerank("q", ["a", "abcd"]) == [0.5, 3.5]
    finally:
        await close_ml_client()
        client_spans.uninstrument()
        server.should_exit = True
        thread.join(timeout=10)

    (call,) = [span for span in app_side.get_finished_spans() if span.name != "job"]
    (inside,) = ml_side.get_finished_spans()
    assert (inside.context.trace_id, inside.parent.span_id) == (call.context.trace_id, call.context.span_id)
    assert inside.name == "POST /rerank"
