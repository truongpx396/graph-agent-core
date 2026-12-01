"""OpenTelemetry SDK wiring: installs the MeterProvider every Counter/Histogram in app/core/metrics.py records
against, and the TracerProvider behind app/core/spans.py.

Push, not pull: every instrumented process (the API and each scaled agent_worker.py/ingest_worker.py replica,
pattern 43) pushes metrics via OTLP to a shared otel-collector, which exposes one aggregated Prometheus
target. The old pull-based /metrics on the API alone could never see a worker's metrics; nothing scrapes a
worker.

Call `configure_telemetry(service_name)` once, at real process startup (app/adapters/inbound/api/main.py's `lifespan`, or a
worker/channel's `__main__`), NEVER at import time. Unlike `logging_config.configure_logging()` (freely
re-callable), OTel's `set_meter_provider` is call-once; a second call just warns and is ignored. Keeping it
inside `lifespan` (never entered under pytest, see tests/adapters/inbound/api/test_api.py) stops a real network-bound
OTLPMetricExporter from winning that race against a test's own MeterProvider during `pytest -q`.

Import order against app/core/metrics.py doesn't matter: `get_meter(...)`, called at that module's import
time, returns a proxy that defers real instrument creation until a MeterProvider is installed, then replays
it.
"""
import logging

from opentelemetry import metrics as metrics_api
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

from app.core import spans
from app.core.config import OTEL_EXPORTER_OTLP_ENDPOINT, OTEL_TRACES_SAMPLE_RATIO
from app.platform import client_spans

logger = logging.getLogger(__name__)

# The OTel SDK's default histogram buckets (0..10000, tuned for millisecond
# web requests) put every real turn in this app's 1-90s range into a single
# bucket — no usable resolution. These instead resolve sub-second tool
# calls up to REQUEST_TIMEOUT_SECONDS (60s default) with headroom.
_LATENCY_BUCKETS_SECONDS = (0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 30.0, 60.0, 90.0, 120.0)
# Matches MAX_ITERATIONS_PER_TURN's realistic range (app/agent/graph/core.py).
_ITERATION_BUCKETS = (1, 2, 3, 4, 5, 7, 10, 15)
# The routing step is a local round trip bounded by ROUTER_TIMEOUT_SECONDS (<= 5 s): the turn-latency buckets above start at 0.5 s and would
# put every healthy decision in the first bucket.
_ROUTE_BUCKETS_SECONDS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)

# How long a job waited for a worker: from nothing (a free worker) up to CHAT_FIRST_RESPONSE_DEADLINE_SECONDS (30 s) and past it, where the API has
# already given up. The turn-latency buckets start at 0.5 s and would put every healthy wait in the first one.
_QUEUE_WAIT_BUCKETS_SECONDS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0)
# What a person waits for the first token: a cache hit answers in a fraction of a second, a cold local model takes tens of seconds.
_FIRST_TOKEN_BUCKETS_SECONDS = (0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0)

_configured = False
_provider: MeterProvider | None = None
_tracer_provider: TracerProvider | None = None


def configure_telemetry(service_name: str) -> None:
    """Idempotent — a second call in the same process is a no-op (this
    process's own guard; OTel's `set_meter_provider` would just warn and
    ignore it anyway, but checking first keeps that warning out of normal
    single-call operation).

    A blank `OTEL_EXPORTER_OTLP_ENDPOINT` skips setup entirely, leaving
    the OTel API's own default no-op MeterProvider in place —
    app/core/metrics.py's `get_meter(...)` proxy already tolerates that
    (see this module's own docstring: it just defers real instrument
    creation forever, never raising). For a real subprocess with no
    otel-collector anywhere nearby to receive anything (see that
    setting's own comment, app/core/config.py) — not something a real
    deployment would ever set."""
    global _configured, _provider, _tracer_provider
    if _configured:
        return
    _configured = True

    if not OTEL_EXPORTER_OTLP_ENDPOINT:
        logger.info("telemetry_disabled", extra={"service_name": service_name})
        return

    _provider = _build_provider(service_name)
    metrics_api.set_meter_provider(_provider)
    # Ours alone, never `trace.set_tracer_provider` (app/core/spans.py).
    _tracer_provider = _build_tracer_provider(service_name)
    spans.install(_tracer_provider.get_tracer(client_spans.OUR_SCOPE))
    # Postgres, Redis and HTTP calls made inside one of our spans, on the same provider. Before any pool is opened.
    client_spans.instrument(_tracer_provider, client_spans.known_services())
    logger.info(
        "telemetry_configured",
        extra={
            "service_name": service_name,
            "otlp_endpoint": f"{OTEL_EXPORTER_OTLP_ENDPOINT.rstrip('/')}/v1/metrics",
        },
    )


def _build_provider(service_name: str) -> MeterProvider:
    """The OTLP-exporting `MeterProvider` `configure_telemetry` installs. A
    separate function so a test can build one against a local endpoint without
    touching OTel's call-once global."""
    endpoint = f"{OTEL_EXPORTER_OTLP_ENDPOINT.rstrip('/')}/v1/metrics"
    exporter = OTLPMetricExporter(endpoint=endpoint)
    reader = PeriodicExportingMetricReader(exporter, export_interval_millis=15000)

    views = [
        View(
            instrument_name="agent_latency_seconds",
            aggregation=ExplicitBucketHistogramAggregation(
                boundaries=_LATENCY_BUCKETS_SECONDS
            ),
        ),
        View(
            instrument_name="agent_iterations",
            aggregation=ExplicitBucketHistogramAggregation(
                boundaries=_ITERATION_BUCKETS
            ),
        ),
        View(
            instrument_name="agent_model_route_latency_seconds",
            aggregation=ExplicitBucketHistogramAggregation(
                boundaries=_ROUTE_BUCKETS_SECONDS
            ),
        ),
        View(
            instrument_name="agent_queue_wait_seconds",
            aggregation=ExplicitBucketHistogramAggregation(boundaries=_QUEUE_WAIT_BUCKETS_SECONDS),
        ),
        View(
            instrument_name="agent_first_token_seconds",
            aggregation=ExplicitBucketHistogramAggregation(boundaries=_FIRST_TOKEN_BUCKETS_SECONDS),
        ),
    ]

    return MeterProvider(
        resource=Resource.create({"service.name": service_name}),
        metric_readers=[reader],
        views=views,
    )


def _build_tracer_provider(service_name: str) -> TracerProvider:
    """Spans, batched on a background thread so an unreachable collector never slows a request. The sampling decision is the
    request's (`ParentBased`): a worker follows what the API decided, so a trace is exported whole or not at all. Nothing leaves but what
    `client_spans.metadata_only` allows."""
    sampler = client_spans.NoLoneCalls(ParentBased(TraceIdRatioBased(OTEL_TRACES_SAMPLE_RATIO)))
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}), sampler=sampler)
    exporter = client_spans.MetadataOnlyExporter(
        OTLPSpanExporter(endpoint=f"{OTEL_EXPORTER_OTLP_ENDPOINT.rstrip('/')}/v1/traces"), client_spans.known_services()
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


def shutdown_telemetry() -> None:
    """Push whatever has been recorded, then stop the exporter. For a
    short-lived process (a cron job): the exporter pushes on a 15 s timer, so a
    job that finishes sooner would otherwise export NOTHING — and the metrics
    that matter most from an unattended job are its failures (spec 008, B22).
    Idempotent, a no-op if telemetry was never configured, and never raises: an
    unreachable collector must not turn a finished job into a failed one."""
    global _provider, _tracer_provider
    provider, _provider = _provider, None
    tracer_provider, _tracer_provider = _tracer_provider, None
    if tracer_provider is not None:
        client_spans.uninstrument()
        try:
            tracer_provider.shutdown()  # flushes what is batched
        except Exception as exc:  # noqa: BLE001 - same reason as the metrics below: never fail a finished job
            logger.warning("telemetry_shutdown_failed", extra={"error_class": type(exc).__name__})
    if provider is None:
        return
    try:
        provider.force_flush()
    except Exception as exc:  # noqa: BLE001 - a flush failing must not fail the job
        logger.warning("telemetry_flush_failed", extra={"error_class": type(exc).__name__})
    try:
        provider.shutdown()
    except Exception as exc:  # noqa: BLE001 - same
        logger.warning("telemetry_shutdown_failed", extra={"error_class": type(exc).__name__})
