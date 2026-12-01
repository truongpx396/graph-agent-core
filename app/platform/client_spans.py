"""A client span for each call to a backing service (Postgres, Redis, and over HTTP: Qdrant, the model gateway, the ML service, ...), from
OpenTelemetry's own instrumentations, made fit to export (RUNTIME_PATTERNS.md 113).

As shipped they record more than this app allows, which a real run showed: an exception's message (a Postgres error quotes the values), a
whole URL (the Telegram Bot API has the token in the path; a query can be a person's words) and a `traceparent` header on every request,
whoever it goes to. So:

- `MetadataOnlyExporter` stands between the SDK and the collector and rebuilds each span: no event, no status message, and for a span a
  library made only the attributes listed here. A URL keeps its path, never its query, and only for a service this deployment's settings name.
- the headers the HTTP instrumentation adds are taken off again before the request leaves, except for a service that reads them.
- `NoLoneCalls`: a call with no span above it makes none, or an idle worker's polling is a trace every few seconds.

A call made once per streamed token or per poll is silenced where it is made (`app.core.spans.quiet`).
"""
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

import httpx
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.utils import unwrap
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import Decision, Sampler, SamplingResult
from opentelemetry.trace import Link, SpanKind, Status, TraceState
from opentelemetry.util.types import AttributeValue
from wrapt import wrap_function_wrapper

from app.core.config import settings

# The scope of the spans this app writes by hand (app/platform/telemetry.py): their attributes are chosen where they are set.
OUR_SCOPE = "agent-core"

# Services that read an incoming trace context (the ML service's spans join the caller's trace). Nobody else is sent one.
_SEND_CONTEXT_TO: frozenset[str] = frozenset({"ml-service"})
_CONTEXT_HEADERS = ("traceparent", "tracestate", "baggage")

_MAX_STATEMENT_CHARS = 1000
# Postgres and Redis. `db.statement` is the statement's text with placeholders (`%s`) or the command with its arguments as `?`: never a value.
_DB_ATTRIBUTES = (
    "db.system", "db.system.name", "db.name", "db.namespace", "db.redis.pipeline_length", "net.peer.name", "net.peer.port", "server.address",
    "server.port", "error.type",
)
_STATEMENT_ATTRIBUTES = ("db.statement", "db.query.text")
_HTTP_ATTRIBUTES = ("http.method", "http.request.method", "http.status_code", "http.response.status_code", "error.type")
_METHOD_ATTRIBUTES = ("http.request.method", "http.method")
_URL_ATTRIBUTES = ("url.full", "http.url")
_DEFAULT_PORTS = {"http": 80, "https": 443}

Services = Mapping[tuple[str, int], str]


def _address(url: str) -> tuple[str, int] | None:
    parts = urlsplit(url if "//" in url else f"//{url}")
    try:
        port = parts.port or _DEFAULT_PORTS.get(parts.scheme or "http")
    except ValueError:  # not a number
        return None
    return (parts.hostname, port) if parts.hostname and port else None


def known_services() -> dict[tuple[str, int], str]:
    """(host, port) -> name, for the HTTP services this deployment runs. Everything else is "external"."""
    configured = {
        "litellm": settings.openai_api_base,
        "qdrant": settings.qdrant_url,
        "ml-service": settings.ml_service_url,
        "crawl4ai": settings.crawl4ai_server_url,
        "prometheus": settings.prometheus_url,
        "langfuse": settings.langfuse_host,
        "authlimit": settings.authlimit_keys_url,
        "casdoor": settings.mcp_gateway_jwks_url,
    }
    found: dict[tuple[str, int], str] = {}
    for name, url in configured.items():
        address = _address(url) if url else None
        if address is not None:
            found.setdefault(address, name)
    return found


def _error_class(span: ReadableSpan) -> str | None:
    """The class of the exception a library recorded, without its module, as `spans.failed` writes it."""
    for event in span.events:
        recorded = (event.attributes or {}).get("exception.type")
        if recorded:
            return str(recorded).rsplit(".", 1)[-1]
    return None


def _database(span: ReadableSpan, attributes: Mapping[str, AttributeValue]) -> tuple[str, dict[str, AttributeValue]]:
    kept = {name: attributes[name] for name in _DB_ATTRIBUTES if name in attributes}
    for name in _STATEMENT_ATTRIBUTES:
        if name in attributes:
            kept[name] = str(attributes[name])[:_MAX_STATEMENT_CHARS]
    system = str(attributes.get("db.system") or attributes.get("db.system.name"))
    database = attributes.get("db.name") or attributes.get("db.namespace")
    # "postgresql SELECT appdata", "redis XADD": which store and what was asked of it, readable in the trace's tree.
    if system == "postgresql":
        parts = [system, span.name.upper(), str(database or "")]  # a statement written `select ...` is named like the others
    else:
        parts = [system, span.name]
    return " ".join(part for part in parts if part), kept


def _http(attributes: Mapping[str, AttributeValue], services: Services) -> tuple[str, dict[str, AttributeValue]]:
    kept = {name: attributes[name] for name in _HTTP_ATTRIBUTES if name in attributes}
    method = next((str(attributes[name]) for name in _METHOD_ATTRIBUTES if name in attributes), "HTTP")
    url = next((str(attributes[name]) for name in _URL_ATTRIBUTES if name in attributes), "")
    address = _address(url) if url else None
    service = services.get(address) if address is not None else None
    if service is None:
        kept["peer.service"] = "external"
        return f"{method} external", kept
    path = urlsplit(url).path or "/"
    kept["peer.service"] = service
    kept["url.path"] = path
    return f"{method} {service} {path}", kept


def metadata_only(span: ReadableSpan, services: Services) -> ReadableSpan:
    """`span` as it may be exported. Ours keep their attributes; a library's are rebuilt from the lists above, so an attribute nobody
    listed (a new version's, another library's) is left behind rather than let through."""
    name = span.name
    attributes: Mapping[str, AttributeValue] = span.attributes or {}
    scope = span.instrumentation_scope
    if scope is None or scope.name != OUR_SCOPE:
        if "db.system" in attributes or "db.system.name" in attributes:
            name, kept = _database(span, attributes)
        elif any(key in attributes for key in _METHOD_ATTRIBUTES):
            name, kept = _http(attributes, services)
        else:
            kept = {key: attributes[key] for key in ("error.type",) if key in attributes}
        error = _error_class(span)
        if error and "error.type" not in kept:
            kept["error.type"] = error
        attributes = kept
    return ReadableSpan(
        name=name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=attributes,
        events=(),
        links=span.links,
        kind=span.kind,
        status=Status(span.status.status_code),
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=scope,
    )


class MetadataOnlyExporter(SpanExporter):
    """Every span passes through `metadata_only` on its way out: one place decides what leaves the process."""

    def __init__(self, inner: SpanExporter, services: Services) -> None:
        self._inner = inner
        self._services = services

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._inner.export([metadata_only(span, self._services) for span in spans])

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


class NoLoneCalls(Sampler):
    """A call to another system is recorded only as part of something: a request or a job. Without a span above it (a poll, a heartbeat, a
    library's background upload) it would be a trace of one span, thousands an hour."""

    def __init__(self, inner: Sampler) -> None:
        self._inner = inner

    def should_sample(
        self,
        parent_context: Context | None,
        trace_id: int,
        name: str,
        kind: SpanKind | None = None,
        attributes: Mapping[str, AttributeValue] | None = None,
        links: Sequence[Link] | None = None,
        trace_state: TraceState | None = None,
    ) -> SamplingResult:
        if kind is SpanKind.CLIENT and not trace.get_current_span(parent_context).get_span_context().is_valid:
            return SamplingResult(Decision.DROP)
        return self._inner.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

    def get_description(self) -> str:
        return f"NoLoneCalls({self._inner.get_description()})"


def _without_context(services: Services) -> Callable[[httpx.Request], None]:
    def strip(request: httpx.Request) -> None:
        port = request.url.port or _DEFAULT_PORTS.get(request.url.scheme, 80)
        if services.get((request.url.host, port)) in _SEND_CONTEXT_TO:
            return
        for header in _CONTEXT_HEADERS:
            request.headers.pop(header, None)

    return strip


_instrumented = False


def instrument(tracer_provider: TracerProvider, services: Services) -> None:
    """Patch the three client libraries, once, before any pool is opened (a Postgres connection made earlier is not traced). Their own
    metrics are off: they would label a series with whatever host a request went to."""
    global _instrumented
    if _instrumented:
        return
    _instrumented = True
    strip = _without_context(services)

    def sync_send(wrapped: Callable[..., Any], instance: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        strip(args[0] if args else kwargs["request"])
        return wrapped(*args, **kwargs)

    async def async_send(wrapped: Callable[..., Any], instance: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        strip(args[0] if args else kwargs["request"])
        return await wrapped(*args, **kwargs)

    # BEFORE the instrumentation, so that it wraps these: it adds the headers, then calls down to here, which takes them off.
    wrap_function_wrapper("httpx", "HTTPTransport.handle_request", sync_send)
    wrap_function_wrapper("httpx", "AsyncHTTPTransport.handle_async_request", async_send)
    meter = NoOpMeterProvider()
    HTTPXClientInstrumentor().instrument(tracer_provider=tracer_provider, meter_provider=meter)
    PsycopgInstrumentor().instrument(tracer_provider=tracer_provider)
    RedisInstrumentor().instrument(tracer_provider=tracer_provider)


def uninstrument() -> None:
    """Take the patches off again, in the reverse order. For tests: a process that serves instruments once and exits."""
    global _instrumented
    if not _instrumented:
        return
    _instrumented = False
    HTTPXClientInstrumentor().uninstrument()
    PsycopgInstrumentor().uninstrument()
    RedisInstrumentor().uninstrument()
    unwrap(httpx.HTTPTransport, "handle_request")
    unwrap(httpx.AsyncHTTPTransport, "handle_async_request")
