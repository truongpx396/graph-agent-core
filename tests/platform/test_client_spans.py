"""The client spans of the backing services: what one may carry, which calls make one, and where the trace context goes
(app/platform/client_spans.py, RUNTIME_PATTERNS.md 113). Real client libraries against local sockets; a real Postgres and Redis are in
tests/integration/test_client_spans.py."""
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
import redis
from opentelemetry.instrumentation import dbapi
from opentelemetry.instrumentation.utils import is_instrumentation_enabled
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import StatusCode
from qdrant_client import AsyncQdrantClient

from app.adapters.inbound.workers import streams
from app.adapters.outbound.litellm.chat_model import OpenAiChatModels
from app.adapters.outbound.redis import queue
from app.core import spans
from app.platform import client_spans
from tests.adapters.outbound.redis.test_queue import FakeRedis

_COMPLETION = {
    "id": "c1", "object": "chat.completion", "created": 0, "model": "chat",
    "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hello"}}],
}
_COLLECTIONS = {"result": {"collections": []}, "status": "ok", "time": 0}


class _Server:
    def __init__(self) -> None:
        received: list[tuple[str, dict[str, str]]] = []

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                received.append((self.path, {name.lower(): value for name, value in self.headers.items()}))
                self.rfile.read(int(self.headers.get("content-length") or 0))
                body = json.dumps(_COMPLETION if "completions" in self.path else _COLLECTIONS).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, *args: object) -> None:
                pass

        self.received = received
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def ours(monkeypatch):
    """A service the deployment's settings name, and (`outside`) one they do not."""
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = _Server()
    yield server
    server.close()


@pytest.fixture
def outside(monkeypatch):
    server = _Server()
    yield server
    server.close()


@pytest.fixture
def traced(ours, monkeypatch):
    """The three libraries patched as `configure_telemetry` patches them, exporting to memory through the same filter and sampler."""
    exporter = InMemorySpanExporter()
    services = {("127.0.0.1", ours.port): "store"}
    provider = TracerProvider(sampler=client_spans.NoLoneCalls(ALWAYS_ON))
    provider.add_span_processor(SimpleSpanProcessor(client_spans.MetadataOnlyExporter(exporter, services)))
    monkeypatch.setattr(spans, "_tracer", provider.get_tracer(client_spans.OUR_SCOPE))
    client_spans.instrument(provider, services)
    try:
        yield exporter, provider
    finally:
        client_spans.uninstrument()


def _library_spans(exporter: InMemorySpanExporter) -> list:
    return [span for span in exporter.get_finished_spans() if span.instrumentation_scope.name != client_spans.OUR_SCOPE]


def _everything(exporter: InMemorySpanExporter) -> str:
    return json.dumps(
        [
            [span.name, dict(span.attributes), span.status.description, [str(event.attributes) for event in span.events]]
            for span in exporter.get_finished_spans()
        ]
    )


def test_a_url_is_kept_as_a_path_and_only_for_a_service_this_deployment_runs(traced, ours, outside):
    exporter, _ = traced
    with spans.span("job"), httpx.Client(trust_env=False) as client:
        client.get(f"{ours.url}/collections/docs?q=my+private+question")
        client.get(f"{outside.url}/bot123456:SECRET-TOKEN/getUpdates?q=my+private+question")

    to_ours, to_outside = _library_spans(exporter)
    assert (to_ours.name, to_ours.attributes["peer.service"], to_ours.attributes["url.path"]) == (
        "GET store /collections/docs", "store", "/collections/docs",
    )
    assert (to_outside.name, to_outside.attributes["peer.service"]) == ("GET external", "external")
    assert "url.path" not in to_outside.attributes
    for secret in ("SECRET-TOKEN", "private", str(outside.port)):
        assert secret not in _everything(exporter)


def test_the_trace_context_is_not_sent_to_anyone_who_does_not_read_it(traced, ours, outside):
    with spans.span("job"), httpx.Client(trust_env=False) as client:
        client.get(f"{ours.url}/a")
        client.get(f"{outside.url}/b")
    for server in (ours, outside):
        ((_, headers),) = server.received
        assert not {"traceparent", "tracestate", "baggage"} & headers.keys()


async def test_a_service_that_reads_the_context_is_sent_it_and_nobody_else(traced, ours, outside, monkeypatch):
    monkeypatch.setattr(client_spans, "_SEND_CONTEXT_TO", frozenset({"store"}))
    with spans.span("job"):
        trace_id = spans.current_ids()["trace_id"]
        async with httpx.AsyncClient(trust_env=False) as client:
            await client.get(f"{ours.url}/a")
            await client.get(f"{outside.url}/b")
    assert trace_id in ours.received[0][1]["traceparent"]
    assert "traceparent" not in outside.received[0][1]


def test_a_failed_statement_exports_its_class_and_never_its_message(traced):
    """The instrumentation records the exception's text by default, and Postgres quotes the values of the row it refused."""
    exporter, provider = traced

    class RefusedError(Exception):
        pass

    class Cursor:
        def execute(self, statement, params=None):
            raise RefusedError("duplicate key: Key (email)=(someone@example.com) already exists")

    class Connection:
        def cursor(self):
            return Cursor()

    integration = dbapi.DatabaseApiIntegration("test", "postgresql", tracer_provider=provider)
    connection = integration.wrapped_connection(lambda: Connection(), (), {})
    with spans.span("job"), pytest.raises(RefusedError):
        connection.cursor().execute("INSERT INTO t (email) VALUES (%s)", ("someone@example.com",))

    (statement,) = _library_spans(exporter)
    assert statement.name == "postgresql INSERT"
    assert (statement.status.status_code, statement.status.description, list(statement.events)) == (StatusCode.ERROR, None, [])
    assert statement.attributes["error.type"] == "RefusedError"
    assert statement.attributes["db.statement"] == "INSERT INTO t (email) VALUES (%s)"
    assert "someone@example.com" not in _everything(exporter)


def test_a_redis_command_is_named_with_its_arguments_masked(traced):
    exporter, _ = traced
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    client = redis.Redis(host="127.0.0.1", port=port, socket_connect_timeout=0.2, retry=None)
    with spans.span("job"), pytest.raises(redis.ConnectionError):
        client.set("answer:acme:what-is-my-salary", "a private answer")

    (command,) = _library_spans(exporter)
    assert (command.name, command.attributes["db.statement"], command.attributes["error.type"]) == ("redis SET", "SET ? ?", "ConnectionError")
    assert command.status.description is None and not command.events
    assert "salary" not in _everything(exporter) and "private" not in _everything(exporter)


def test_a_call_with_no_span_above_it_and_a_quiet_one_make_none(traced, ours):
    exporter, _ = traced
    with httpx.Client(trust_env=False) as client:
        client.get(f"{ours.url}/an-idle-poll")
        with spans.span("job"), spans.quiet():
            client.get(f"{ours.url}/one-per-token")
    assert [span.name for span in exporter.get_finished_spans()] == ["job"]


async def test_the_apps_model_and_vector_store_clients_are_traced(traced, ours):
    """Both are httpx underneath. A release that moved either to another HTTP library would drop its spans without a word."""
    exporter, _ = traced
    model = OpenAiChatModels().build([], model="chat", base_url=ours.url, api_key="k")
    qdrant = AsyncQdrantClient(url=ours.url, check_compatibility=False, trust_env=False)
    with spans.span("job"):
        await model.ainvoke("hi")
        await qdrant.get_collections()
    await qdrant.close()
    assert [span.name for span in _library_spans(exporter)] == ["POST store /chat/completions", "GET store /collections"]


def test_only_listed_attributes_of_a_librarys_span_are_exported(traced):
    exporter, provider = traced
    with spans.span("job", attributes={"agent.node": "agent"}):
        provider.get_tracer("some.library").start_span("work", attributes={"prompt.text": "a person's words"}).end()
    other, job = exporter.get_finished_spans()
    assert dict(other.attributes) == {} and dict(job.attributes) == {"agent.node": "agent"}


class _Watching(FakeRedis):
    """Notes whether instrumentation was on for each call it was asked to make."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[bool] = []

    def pipeline(self, transaction=True):
        pipe = super().pipeline(transaction)
        execute = pipe.execute

        async def watched():
            self.seen.append(is_instrumentation_enabled())
            return await execute()

        pipe.execute = watched
        return pipe

    async def get(self, key):
        self.seen.append(is_instrumentation_enabled())
        return await super().get(key)

    async def xread(self, streams, count=None, block=None):
        self.seen.append(is_instrumentation_enabled())
        return await super().xread(streams, count=count, block=block)


async def test_a_token_and_a_poll_are_quiet_and_the_other_events_are_traced():
    """One Redis transaction per streamed token and a cancel check four times a second would be most of the trace."""
    client = _Watching()
    await streams.publish_result(client, "r1", {"type": "token", "content": "He"})
    await streams.is_cancelled(client, "t1")
    await queue.read_events(client, "results", "0", 10)
    await streams.publish_result(client, "r1", {"type": "done"})
    assert client.seen == [False, False, False, True]


async def test_only_the_ml_service_is_sent_the_context_wherever_the_settings_put_it(ours, outside, monkeypatch):
    """It is the one service that reads it (services/ml-service/ml_service/tracing.py)."""
    monkeypatch.setattr(client_spans.settings, "ml_service_url", ours.url)
    monkeypatch.setattr(client_spans.settings, "qdrant_url", outside.url)
    provider = TracerProvider()
    monkeypatch.setattr(spans, "_tracer", provider.get_tracer(client_spans.OUR_SCOPE))
    client_spans.instrument(provider, client_spans.known_services())
    try:
        with spans.span("job"):
            async with httpx.AsyncClient(trust_env=False) as client:
                await client.post(f"{ours.url}/rerank", json={})
                await client.get(f"{outside.url}/collections")
    finally:
        client_spans.uninstrument()
    assert "traceparent" in ours.received[0][1] and "traceparent" not in outside.received[0][1]


def test_the_services_are_the_ones_the_settings_name(monkeypatch):
    for name, value in (
        ("openai_api_base", "http://litellm:4000/v1"), ("qdrant_url", "http://qdrant:6333"), ("ml_service_url", "http://ml-service"),
        ("authlimit_keys_url", ""),
    ):
        monkeypatch.setattr(client_spans.settings, name, value)
    services = client_spans.known_services()
    assert services[("litellm", 4000)] == "litellm" and services[("qdrant", 6333)] == "qdrant" and services[("ml-service", 80)] == "ml-service"
    assert "authlimit" not in services.values()
