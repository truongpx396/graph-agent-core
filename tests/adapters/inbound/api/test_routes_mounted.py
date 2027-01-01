"""The set of routes `app/adapters/inbound/api/main.py` actually serves.

The suite calls handlers as plain functions, so a router that is defined but never passed to
`include_router` leaves every handler test green while the endpoint answers 404. OpenAPI is built
from what is really mounted, so this pins that set. Adding or removing an endpoint means editing
EXPECTED here on purpose: it is the one place the whole HTTP surface is listed.
"""
from fastapi.testclient import TestClient

from app.adapters.inbound.api import main as api
from credit_billing import metrics
from tests.conftest import metric_value

EXPECTED = {
    ("GET", "/"),
    ("GET", "/health"),
    ("GET", "/health/ready"),
    ("GET", "/usage"),
    ("POST", "/chat/stream/queued"),
    ("POST", "/chat/resume"),
    ("POST", "/chat/cancel"),
    ("POST", "/chat/compact"),
    ("POST", "/chat/feedback"),
    ("GET", "/chat/sessions"),
    ("DELETE", "/chat/sessions/{thread_id}"),
    ("GET", "/chat/sessions/{thread_id}/messages"),
    ("GET", "/chat/sessions/{thread_id}/pending_approval"),
    ("GET", "/chat/sessions/{thread_id}/context"),
    ("GET", "/chat/sessions/{thread_id}/live"),
    ("GET", "/chat/events"),
    ("GET", "/chat/sessions/{thread_id}/steps"),
    ("GET", "/chat/approvals"),
    ("GET", "/v1/runtime"),
    ("POST", "/ingest/upload"),
    ("DELETE", "/ingest/documents"),
    ("GET", "/v1/connectors"),
    ("GET", "/v1/apps"),
    ("GET", "/v1/apps/{app_id}"),
    ("GET", "/v1/apps/{app_id}/logo"),
    ("GET", "/v1/apps/oauth/callback"),
    ("POST", "/v1/apps/{app_id}/connections"),
    ("GET", "/v1/apps/{app_id}/choices/{choice}"),
    ("POST", "/v1/apps/{app_id}/choices/{choice}"),
    ("PATCH", "/v1/apps/connections/{connection_id}"),
    ("DELETE", "/v1/apps/connections/{connection_id}"),
    ("POST", "/v1/apps/connections/{connection_id}/reconnect"),
    ("POST", "/v1/connectors"),
    ("PUT", "/v1/connectors/{connector_id}"),
    ("DELETE", "/v1/connectors/{connector_id}"),
    ("POST", "/v1/connectors/{connector_id}/test"),
    ("POST", "/v1/system-runs"),
    ("GET", "/v1/notices"),
    ("GET", "/v1/knowledge/pages"),
    ("POST", "/v1/knowledge/pages"),
    ("GET", "/v1/knowledge/pages/{page_id}"),
    ("PATCH", "/v1/knowledge/pages/{page_id}"),
    ("POST", "/v1/knowledge/pages/{page_id}/publish"),
    ("POST", "/v1/knowledge/pages/{page_id}/unpublish"),
    ("POST", "/v1/knowledge/pages/{page_id}/facts"),
    ("GET", "/v1/knowledge/review"),
    ("POST", "/v1/knowledge/facts/{fact_id}/decide"),
    ("GET", "/v1/knowledge/documents"),
    ("GET", "/v1/knowledge/export"),
    ("POST", "/v1/knowledge/drafts"),
    ("POST", "/v1/knowledge/drafts/keep"),
    ("GET", "/v1/knowledge/documents/{document_id}/changes"),
    ("GET", "/v1/knowledge/documents/{document_id}"),
    ("GET", "/v1/knowledge/map"),
    ("GET", "/v1/knowledge/search"),
    ("GET", "/v1/knowledge/pages/{page_id}/related"),
    ("GET", "/v1/finance/holds/{invoice_id}/evidence"),
    ("GET", "/v1/finance/overview"),
    ("GET", "/chat/stream/{request_id}"),
    ("GET", "/ingest/stream/{job_id}"),
}
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def test_every_expected_endpoint_is_mounted_and_nothing_else_is():
    mounted = {
        (method.upper(), path)
        for path, operations in api.app.openapi()["paths"].items()
        for method in operations
        if method in HTTP_METHODS
    }
    assert mounted == EXPECTED, f"missing: {sorted(EXPECTED - mounted)}; unexpected: {sorted(mounted - EXPECTED)}"


def test_the_identity_free_endpoints_answer_through_the_real_app():
    # Not through the handler function: through routing, so a bad mount or a UI path that no longer
    # resolves from the router module's own directory shows up here. (No `with`: the lifespan, which
    # needs real services, never runs.)
    client = TestClient(api.app)
    page = client.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "<html" in page.text.lower()
    assert client.get("/health").status_code == 200


def test_the_payment_webhook_is_mounted_though_it_is_deliberately_not_in_the_documented_api():
    """`include_in_schema=False` keeps an unauthenticated, signature-verified endpoint out of /docs, which also
    hides it from the OpenAPI-based check above: so a router that was never passed to `include_router` would
    leave every handler test green while a provider's webhooks answered 404 (and its customers paid for nothing).
    FastAPI does not flatten included routers into `app.routes`, so this proves the mount by behaviour: a request
    through the real app must reach OUR handler, which counts it (a framework 404 would count nothing)."""
    before = metric_value(metrics.agent_billing_webhook_total, provider="unknown", outcome="unknown_provider")

    response = TestClient(api.app).post("/billing/webhooks/nobody-configured", content=b"{}")

    assert response.status_code == 404
    assert metric_value(metrics.agent_billing_webhook_total, provider="unknown", outcome="unknown_provider") == before + 1
