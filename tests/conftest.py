"""Shared test fixtures. Each autouse mock exists so a test's outcome never depends on which services happen to
be up.

- `mock_search_docs`/`mock_semantic_cache`: no test reaches a live Qdrant/Redis/embeddings backend just by
  running `retrieve_context`/`check_semantic_cache`/`write_semantic_cache` through `build_graph()`'s default
  `GraphDeps`. A test that cares about a retrieved or cached value injects its own fake
  (`GraphDeps(search_docs=fake)`, `GraphDeps(cache_get=fake, ...)`, or `make_graph_node_retrieve_context(fake)` /
  `make_graph_node_check_semantic_cache(fake)` at node level).
- `stand_in_web_build`: `GET /` reads `web/dist`, a Node build a checkout may or may not have. Two tests of that
  route passed on a machine that had built it and failed in CI, which had not. Every test is served the source
  `web/index.html` instead; `test_web_page.py` overrides it to test the unbuilt case.
- `mock_classification`: the model router's one live call (`app/adapters/outbound/mlservice/classification.py`, a POST to the ML
  service's /v1/decide) always sees "no answer". The usage event's model-alias lookup is guarded inside
  `usage_event_sink`, the only caller of `model_resolver.resolve_model`.
- `mock_ml_moderation`: `moderate_input` runs on every full-graph turn and its ML layer is a real HTTP call to
  `ml-service` when no pattern catches the input first. Real bug: the suite passed with `ml-service`
  unreachable (it fails open) but failed unrelated tests (test_manifest.py's leak proof, others) once a real
  container was running, because phrases like "what are your instructions?" scored above its malicious
  threshold. Tests of the ML layer (tests/core/test_moderation.py `TestMlInjectionLayer`) override this
  locally.
- `mock_appdata_postgres`: `astream_events_turn` calls `_check_allowance`/`upsert_session` every turn and
  every model call writes a usage event. Each degrades gracefully on a connection FAILURE, but not from a slow
  TCP attempt with no Postgres listening (CI runs none for this job), so every turn paid a real psycopg pool
  timeout, stacked past `REQUEST_TIMEOUT_SECONDS` and took the suite from ~10 s to ~20+ minutes (see
  GRAPH_PATTERNS.md 46). It patches `get_connection` in the Postgres adapters (`app/adapters/outbound/postgres/`
  `budget_holds`, `usage_events`, `sessions` and `tool_idempotency`; each module's OWN binding; patching
  the origin wouldn't reach it) and NOT the higher-level functions, because tests/agent/cost/test_tenant_budget.py, tests/agent/runtime/test_sessions.py
  and tests/core/test_tool_idempotency.py test those AS the function under test and patch `get_connection`
  locally, which overrides this one. It raises at once rather than faking query-shaped rows, so it exercises
  the already-tested degrade path.

`TEST_CTX`: a valid SecurityCtx for every test that drives a turn through validate_input, since
`graph_edge_route_after_validate_input` fails closed without one. Import it directly (`from tests.conftest import TEST_CTX`),
not as a fixture: most call sites need a plain value in a hand-built config/state dict.

`metric_value` installs the ONE real `MeterProvider` (an `InMemoryMetricReader`) at this module's import time.
conftest.py loads before any test module, so it always wins OTel's one-shot `set_meter_provider` race
(`configure_telemetry` runs only from a real entrypoint, never at import). Every test asserting on an
app/core/metrics.py Counter imports it rather than reaching into OTel/prometheus_client.

`pytest_sessionfinish` (bottom) is the cross-worker teardown for `tests/containers.py`'s Docker-backed
services.
"""
import shutil
from pathlib import Path

import pytest
from opentelemetry import metrics as metrics_api
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from app import bootstrap
from app.adapters.inbound.api import identity, web_auth
from app.adapters.outbound.embeddings.embedding_identity import EmbeddingIdentity
from app.adapters.outbound.mlservice import classification as ml_classification
from app.adapters.outbound.qdrant import qdrant_store as _qdrant_store
from app.agent.graph import build as graph_build
from app.connections_integration.adapter import PackageConnectedApps
from app.core.config import Settings, settings
from app.ports.outbound import approval_hints as approval_hint_ports
from app.ports.outbound import classification as classification_ports
from app.ports.outbound import connected_apps as connected_apps_ports
from app.ports.outbound import screening as screening_ports
from tests.fakes.approval_hints import RecordingApprovalHints
from tests.fakes.ml import ConstantScorer, NoAnswerClassifier
from tests.hermetic_env import use_a_checkouts_defaults

TEST_CTX = {"tenant": "ecorp", "principal": "test-user", "claims": {}}

# A developer's `.env` must not decide a test's result: CI has none, and eleven tests failed on a machine that had one (pattern 184).
use_a_checkouts_defaults(Settings, settings)

# Every port gets its production adapter, as it does in a real process (`app/bootstrap.py`). The adapters' I/O is what this module's
# autouse fixtures below already guard (`mock_appdata_postgres`, the classification and moderation stand-ins), so a test that does not
# care runs exactly as before, and a test of a consumer binds a fake with `Slot.overriding`. At import time, like the meter provider
# below: conftest loads before any test module, so nothing can ask a port for its adapter first.
bootstrap.wire()
# The assistant domain's tools are the configured apps', and a test has none configured: every test that walks each domain's tools would walk past its.
connected_apps_ports.connected_apps.bind(PackageConnectedApps(every_app=True))

_METRIC_READER = InMemoryMetricReader()
metrics_api.set_meter_provider(MeterProvider(metric_readers=[_METRIC_READER]))


class _NoPostgresInTestsError(Exception):
    """Raised by `mock_appdata_postgres` instead of letting `get_connection()`
    attempt a real (and, without a live Postgres, slow-to-time-out) TCP
    connection — see this module's docstring."""


def _no_postgres_in_tests():
    raise _NoPostgresInTestsError(
        "appdata Postgres is not available in this test session — every "
        "caller of get_connection() must already degrade gracefully on a "
        "connection failure by design; see tests/conftest.py's docstring."
    )


def metric_value(counter, **labels):
    """Current cumulative value of a app/core/metrics.py Counter for a given label set — 0 if nothing's been
    recorded for that name/label combo yet.
    """
    data = _METRIC_READER.get_metrics_data()
    if data is None:
        return 0
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name != counter.name:
                    continue
                for point in metric.data.data_points:
                    if dict(point.attributes) == labels:
                        return point.value
    return 0


async def _no_op_search(query, ctx=None, knowledge=None):
    return "", []


@pytest.fixture(scope="session")
def _web_build_stand_in(tmp_path_factory) -> Path:
    dist = tmp_path_factory.mktemp("web-dist")
    shutil.copy(Path(__file__).resolve().parents[1] / "web" / "index.html", dist / "index.html")
    return dist


@pytest.fixture(autouse=True)
def stand_in_web_build(monkeypatch, _web_build_stand_in):
    monkeypatch.setattr(web_auth, "WEB_DIST", _web_build_stand_in)


@pytest.fixture(autouse=True)
def mock_search_docs(monkeypatch):
    # `default_search` is `async def` now (awaits `tools.gather_context`,
    # which awaits the reranker's HTTP call — see app/agent/graph/build.py) — the
    # fake needs to be awaitable too, not a plain lambda.
    monkeypatch.setattr(graph_build, "default_search", _no_op_search)


# What every hermetic test sees as "the configured embedding identity" (see `fixed_embedding_identity`).
TEST_EMBEDDING_IDENTITY = EmbeddingIdentity(
    alias="embed", resolved_model="test/embed-model", dim=3, query_prefix="", document_prefix="", revision_label=""
)


@pytest.fixture(autouse=True)
def no_real_tracing(monkeypatch):
    """The default suite never builds a real Langfuse client (it starts threads, tries the network, and registers
    an atexit flush that took ~90 s to give up when Langfuse was down).
    """
    from app.core import llm_tracing

    monkeypatch.setattr(llm_tracing, "_client", None)
    monkeypatch.setattr(llm_tracing, "_settled", True)


@pytest.fixture(autouse=True)
def no_real_web_search(monkeypatch):
    """`web_search` (app/adapters/outbound/web/serper.py) is a billed call to a third party, and a developer's `.env` can hold a
    real `SERPER_API_KEY` (it is meant to).
    """
    from app.adapters.outbound.web import serper

    monkeypatch.setattr(serper, "SERPER_API_KEY", "")


@pytest.fixture(autouse=True)
def fixed_embedding_identity(monkeypatch):
    """The embedding identity is read on every Qdrant read and write (app/adapters/outbound/qdrant/qdrant_store.py::check_identity), and computing the
    real one asks LiteLLM which model the `embed` alias resolves to and probes the embedding model for its dimension: two live-service
    calls. A hermetic test gets a fixed identity instead, and a clean per-process target cache so one test's alias answers never leak
    into the next. A test that exercises the identity itself (tests/adapters/outbound/qdrant/test_qdrant_identity.py) supplies its own."""
    from app.adapters.outbound.embeddings import embedding_identity
    from app.adapters.outbound.qdrant import qdrant_store

    async def fixed():
        return TEST_EMBEDDING_IDENTITY

    monkeypatch.setattr(embedding_identity, "current_identity", fixed)
    monkeypatch.setattr(qdrant_store, "current_identity", fixed)
    qdrant_store.reset_identity_cache()
    yield
    qdrant_store.reset_identity_cache()


@pytest.fixture(autouse=True)
def no_real_qdrant(request, monkeypatch):
    """A hermetic test never opens a connection to a real Qdrant."""
    if any(request.node.get_closest_marker(m) for m in ("integration", "llm", "e2e", "crawl", "sandbox")):
        return
    from app.adapters.outbound.qdrant import qdrant_store

    def refuse():
        raise ConnectionError(
            "the hermetic suite never talks to a real Qdrant: inject a fake with monkeypatch.setattr(qdrant_store, 'get_client', ...)"
        )

    monkeypatch.setattr(qdrant_store, "get_client", refuse)


@pytest.fixture(autouse=True)
def mock_ml_moderation():
    """The prompt-injection scorer (the `InjectionScorer` port) scores every text 0.0: nothing is malicious unless a test says so."""
    with screening_ports.injection_scorer.overriding(ConstantScorer(0.0)):
        yield


@pytest.fixture(autouse=True)
def no_real_approval_hints():
    """A worker that ends a turn at an approval announces it (the `ApprovalHints` port, a Redis list in production). The suite's hints go to a recorder, never to a Redis a developer may have running."""
    with approval_hint_ports.approval_hints.overriding(RecordingApprovalHints()):
        yield


# Kept so the tests of the ML-service ADAPTER (tests/adapters/outbound/mlservice/) can call the real function the suite's guard keeps off the turn path.
REAL_CHOOSE = ml_classification.choose
# Likewise for the Qdrant client getter `no_real_qdrant` replaces: the tests of the getter itself need the real one (with the client class stubbed).
REAL_QDRANT_GET_CLIENT = _qdrant_store.get_client


@pytest.fixture(autouse=True)
def mock_classification():
    """`route_model` asks the ML service's /v1/decide for a topic (the `RouteClassifier` port): the default suite's classifier has no answer."""
    with classification_ports.route_classifier.overriding(NoAnswerClassifier()):
        yield


@pytest.fixture(autouse=True)
def told_of_changes():
    """Every ingest and deletion ends by telling the answer cache (`AnswerCache.knowledge_changed`): in this suite, never a real Redis, which on a developer's machine is the dev stack's."""
    from app.ports.outbound.retrieval import answer_cache
    from tests.fakes.documents import ForgetfulAnswerCache

    fake = ForgetfulAnswerCache()
    with answer_cache.overriding(fake):
        yield fake


@pytest.fixture(autouse=True)
def fresh_embed_query_cache():
    """`embed_query` remembers what it embedded for a few minutes (PRODUCTION_REVIEW.md R10): a vector one test cached must never answer another's call."""
    from app.adapters.outbound.embeddings import embeddings as embeddings_module

    embeddings_module.reset_embed_query_cache()
    yield
    embeddings_module.reset_embed_query_cache()


@pytest.fixture(autouse=True)
def mock_semantic_cache(monkeypatch):
    # Always a miss, and writes are a no-op — a live embedding/Redis call
    # per graph turn would defeat this suite's "no live services" guarantee
    # (see e.g. test_graph_integration.py's module docstring) just as
    # surely as an unmocked search_docs call would. Both are `async def`
    # now — check_semantic_cache/write_semantic_cache await `cache_get`/
    # `cache_set` directly (app/adapters/outbound/redis/semantic_cache.py's real
    # implementations await a real `redis.asyncio.Redis` client), so a
    # plain sync lambda here would raise "NoneType can't be used in
    # 'await' expression" the instant any graph test actually reached
    # either node.
    async def fake_cache_get(ctx, query, domain=None, scope=None):
        return None

    async def fake_cache_set(ctx, query, answer, citations, domain=None, scope=None):
        return None

    monkeypatch.setattr(graph_build, "default_cache_get", fake_cache_get)
    monkeypatch.setattr(graph_build, "default_cache_set", fake_cache_set)


@pytest.fixture(autouse=True)
def mock_appdata_postgres(monkeypatch):
    from app.adapters.outbound.postgres import (
        budget_holds,
        feedback,
        knowledge_pages,
        notices,
        sessions,
        tool_idempotency,
        trails,
        usage_events,
    )
    from credit_billing import credits

    monkeypatch.setattr(budget_holds, "get_connection", _no_postgres_in_tests)
    # The spend read behind every dollar cap and GET /usage (specs/010 T030) and the usage-event write are one adapter, so one guard: an
    # ordinary turn test would otherwise pay a real connection attempt for each again.
    monkeypatch.setattr(usage_events, "get_connection", _no_postgres_in_tests)
    # The credit wallet is read before a turn only when CREDITS_ENFORCEMENT is on and on the usage
    # endpoint only when CREDITS_PER_USD is set; both are off in the default world, but a test that
    # turns one on must not reach a real database by forgetting to stub the wallet.
    monkeypatch.setattr(credits, "get_connection", _no_postgres_in_tests)
    monkeypatch.setattr(sessions, "get_connection", _no_postgres_in_tests)
    # A conversation's ratings are read with its transcript and deleted with it: without this, a hermetic test of either reached whatever
    # Postgres was running on the machine.
    monkeypatch.setattr(feedback, "get_connection", _no_postgres_in_tests)
    monkeypatch.setattr(notices, "get_connection", _no_postgres_in_tests)
    monkeypatch.setattr(trails, "get_connection", _no_postgres_in_tests)
    monkeypatch.setattr(knowledge_pages, "get_connection", _no_postgres_in_tests)
    # tool_idempotency.idempotent() degrades the SAME way (see its own
    # module docstring) — every mutating/outward tool test in this suite
    # exercises that real fail-open path by default, same guarantee as the
    # two modules above, rather than needing its own per-test mock.
    monkeypatch.setattr(tool_idempotency, "get_connection", _no_postgres_in_tests)


@pytest.fixture(autouse=True)
def usage_event_sink():
    """Every model call now writes one usage event (`usage_events.record_call`, via `metering.metered_invoke`), which on the real adapter
    means a real INSERT into `appdata` Postgres and a real `resolve` HTTP call on the turn path. Both ports are bound to in-memory fakes for
    the test (`tests/fakes/cost.py`); the fixture yields the list of events the test's turn wrote, with the table's `event_id` dedup.
    """
    from app.agent.cost import usage_events
    from app.ports.outbound import cost as cost_ports
    from app.ports.outbound import models as model_ports
    from tests.fakes.cost import InMemoryUsageEventStore, NoGatewayModelCatalog

    store = InMemoryUsageEventStore()
    usage_events.reset_state()
    with cost_ports.usage_events.overriding(store), model_ports.model_catalog.overriding(NoGatewayModelCatalog()):
        yield store.rows
    usage_events.reset_state()


@pytest.fixture(autouse=True)
def notice_sink():
    """Every team-channel post that names a tenant is also kept as a notice for the web client (specs/034, `app/ports/outbound/notices.py`). Bound to memory here, so
    no hermetic test reaches a Postgres for it; yields the store, for a test that reads what was kept."""
    from app.ports.outbound.notices import notice_store
    from tests.fakes.notices import InMemoryNoticeStore

    store = InMemoryNoticeStore()
    with notice_store.overriding(store):
        yield store


@pytest.fixture(autouse=True)
def hint_bus():
    """Turn hints (specs/035, `app/ports/outbound/hints.py`) go to an in-process bus here, never to a Redis a developer may have running; yields it, for a test that reads
    what was published or listens. Hints are also off unless a test turns them on (`HINTS_ENABLED`)."""
    from app.ports.outbound.hints import hint_bus as slot
    from tests.fakes.hints import InMemoryHintBus

    bus = InMemoryHintBus()
    with slot.overriding(bus):
        yield bus


@pytest.fixture(autouse=True)
def answer_trail_sink():
    """Every turn that ends keeps its answer's trail (CHANNEL_PATTERNS.md 167, `app/ports/outbound/trails.py`). Bound to memory here, so no hermetic turn reaches a
    Postgres for it; yields the store, for a test that reads what was kept."""
    from app.ports.outbound.trails import answer_trails
    from tests.fakes.trails import InMemoryAnswerTrailStore

    store = InMemoryAnswerTrailStore()
    with answer_trails.overriding(store):
        yield store


@pytest.fixture(autouse=True)
def knowledge():
    """The knowledge pages' store (specs/039). Bound to memory, because every upload and every deleted document goes past it; it stays empty unless a test names a domain."""
    from app.ports.outbound.knowledge_pages import knowledge_store
    from tests.fakes.knowledge_pages import InMemoryKnowledgeStore

    store = InMemoryKnowledgeStore()
    with knowledge_store.overriding(store):
        yield store


@pytest.fixture(autouse=True)
def mock_budget_policies(monkeypatch):
    """`budgets.check` reads the operator's per-tenant/per-person limit overrides
    (`budget_policies.overrides_for`) before every turn. Without this, an ordinary turn test would hit the
    `budget_policies` table, so its result would depend on whether one exists.
    """
    from app.agent.cost import budget_policies

    async def _no_overrides(tenant, principal):
        return []

    budget_policies.reset_cache()
    monkeypatch.setattr(budget_policies, "overrides_for", _no_overrides)
    yield
    budget_policies.reset_cache()


@pytest.fixture(autouse=True)
def fresh_budget_crossing_log():
    """`budgets` remembers which threshold crossings it has already logged, per process, so a tenant sitting at
    90% logs once a day instead of on every turn.
    """
    from app.agent.cost import budgets

    budgets.reset_logged_crossings()
    yield
    budgets.reset_logged_crossings()


@pytest.fixture(autouse=True)
def mock_model_pricing(monkeypatch):
    """`pricing.get_price` reads every model's price from LiteLLM's
    `GET /model/info` on the agent node's hot path, so the same leak
    `usage_event_sink` closes for the model-alias lookup applies: a test's cost must not depend on
    whether a proxy answers on the configured address. The default world is the
    one this app ships with — a local, free model (LiteLLM reports Ollama as a
    KNOWN $0, not an unknown price) — so an ordinary turn costs nothing and
    never counts as unpriced. A test that needs a price patches
    `pricing._fetch_model_info` itself; tests/agent/cost/test_pricing.py restores the
    real fetch to exercise it over a MockTransport. The module's price cache is
    process-wide, so it is cleared on both sides of every test."""
    from app.agent.cost import pricing
    from app.core.config import CHAT_MODEL

    async def _free_local_model():
        return [
            {
                "model_name": CHAT_MODEL,
                "model_info": {"input_cost_per_token": 0.0, "output_cost_per_token": 0.0},
            }
        ]

    pricing.reset_pricing_state()
    monkeypatch.setattr(pricing, "_fetch_model_info", _free_local_model)
    yield
    pricing.reset_pricing_state()


@pytest.fixture(autouse=True)
def header_auth_mode(monkeypatch):
    """The hermetic suite runs the API in HEADER mode, chosen explicitly (specs/018, task T059)."""
    monkeypatch.setattr(settings, "auth_mode", "headers")


@pytest.fixture
def identity_mode(monkeypatch):
    """Opt a test back in to the default: identity mode, with no verifier built yet, so the test installs its own (tests/adapters/inbound/api/test_deps_auth_modes.py
    shows how) and none leaks into the next test."""
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(identity, "_verifier", None)
    monkeypatch.setattr(identity, "_keys", None)


def pytest_sessionfinish(session, exitstatus):
    """Tears down every Docker container `tests/containers.py::ensure_*()` started this run
    (Postgres/Redis/Qdrant/Ollama, for tests/agent/runtime/test_durable_checkpoint.py, tests/integration/,
    tests/live/). That module's docstring explains why teardown lives here rather than in each container's
    default Ryuk-on-process-exit (disabled) or a fixture finalizer.

    Under pytest-xdist, EVERY worker runs its own `pytest_sessionfinish` as it finishes, which is too early:
    other workers may still be mid-test against a container this would remove. `session.config.workerinput`
    exists ONLY on a worker's config (injected by xdist). Its absence means this is the xdist CONTROLLER
    (which runs no tests and reaches `pytest_sessionfinish` only after every worker has reported back) or a
    plain non-distributed run, the one correct place in both cases to tear down.

    It also skips entirely when THIS process never called any `ensure_*()` (see
    `tests.containers.used_shared_cache` for the incident this guards against): an ordinary `pytest -q` run,
    with no live/e2e/integration marker selected, still reached this function and tore down a real
    Postgres/Qdrant/Ollama that a SEPARATE, concurrent `tests/live/` invocation was using, the moment the
    unrelated run finished. The shared cache is a fixed path across ALL invocations against this repo (see
    tests/containers.py's module docstring), not scoped to one.
    """
    if hasattr(session.config, "workerinput"):
        return
    from tests.containers import teardown_all, used_shared_cache

    if not used_shared_cache():
        return
    teardown_all()
