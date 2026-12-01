"""A span for each request that arrives inside a caller's trace: what a rerank, a screening, an embedding or a decision took, seen from this
side (the app's RUNTIME_PATTERNS.md 113).

Only inside a SAMPLED trace the caller started: a health probe, a scrape or a request with no `traceparent` makes none. A span holds the
route, the status, how many items were sent and an error's class; never a text. The provider is this app's own, not the global one, so a
library that traces itself is not exported.
"""
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ParentBased, Sampler
from opentelemetry.trace import SpanKind, Status, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SERVICE_NAME = "agent-core-ml-service"
_propagator = TraceContextTextMapPropagator()


def sampler() -> Sampler:
    """Follows the caller and never starts a trace of its own."""
    return ParentBased(ALWAYS_OFF)


def build_provider(endpoint: str) -> TracerProvider:
    """Batched on a background thread: an unreachable collector never slows a request."""
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}), sampler=sampler())
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")))
    return provider


class TracingMiddleware:
    def __init__(self, app: ASGIApp, tracer: Tracer) -> None:
        self.app = app
        self.tracer = tracer

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
        parent = _propagator.extract(headers, context=Context())
        method, status = scope["method"], 500

        async def noting_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        with self.tracer.start_as_current_span(
            method, context=parent, kind=SpanKind.SERVER, record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                await self.app(scope, receive, noting_status)
            except Exception as exc:
                span.set_attribute("error.type", type(exc).__name__)  # the class only: a message can quote the text that was sent
                raise
            finally:
                route = getattr(scope.get("route"), "path", None)
                if route:
                    span.update_name(f"{method} {route}")
                    span.set_attribute("http.route", route)
                span.set_attribute("http.request.method", method)
                span.set_attribute("http.response.status_code", status)
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR))


def note(**counts: int | str) -> None:
    """`ml.<name>` on the request's span, for a handler to say how much work it was given. Nothing when the request is not traced."""
    trace.get_current_span().set_attributes({f"ml.{name}": value for name, value in counts.items()})
