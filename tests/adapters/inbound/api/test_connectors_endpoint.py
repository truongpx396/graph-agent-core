"""`/v1/connectors` (specs/029): the HTTP shape of the Connectors page's rules, which `tests/agent/runtime/test_connectors.py` holds. What matters here is each refusal's status
and that no response ever carries the webhook URL."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import connectors as router
from app.agent.runtime import connectors
from app.ports.outbound import domains
from app.ports.outbound.connectors import connector_sink, connector_store
from tests.conftest import TEST_CTX
from tests.fakes.connectors import InMemoryConnectorStore, RecordingConnectorSink

URL = "https://hooks.slack.com/services/T0000/B0000/abcdefgh1234"
BODY = {"kind": "slack", "name": "#ops-alerts", "webhook_url": URL, "domains": ["ops"], "enabled": True}


class _Catalog:
    def names(self):
        return ["ecorp", "ops", "sales", "support"]


@pytest.fixture
def sink():
    return RecordingConnectorSink()


@pytest.fixture
async def client(sink):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    with connector_store.overriding(InMemoryConnectorStore()), connector_sink.overriding(sink), domains.domain_catalog.overriding(_Catalog()):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http


async def test_create_then_list_shows_the_connector_with_a_hint_and_never_the_url(client):
    created = await client.post("/v1/connectors", json=BODY)
    listed = await client.get("/v1/connectors")

    assert created.status_code == 201
    assert created.json()["webhook_hint"] == "1234" and created.json()["domains"] == ["ops"]
    assert listed.json()["can_edit"] is True and [c["id"] for c in listed.json()["connectors"]] == [created.json()["id"]]
    assert "hooks.slack.com" not in created.text + listed.text


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({**BODY, "webhook_url": "https://evil.example/hook"}, 422),
        ({**BODY, "domains": ["nonsense"]}, 422),
        ({**BODY, "kind": "email"}, 422),
        ({**BODY, "name": ""}, 422),
    ],
)
async def test_a_bad_request_is_a_422(client, body, status):
    assert (await client.post("/v1/connectors", json=body)).status_code == status


async def test_the_limit_is_a_409(client, monkeypatch):
    monkeypatch.setattr(connectors, "MAX_CONNECTORS_PER_TENANT", 1)
    await client.post("/v1/connectors", json=BODY)

    assert (await client.post("/v1/connectors", json=BODY)).status_code == 409


async def test_an_update_keeps_the_url_unless_one_is_sent_and_an_unknown_id_is_a_404(client):
    created = (await client.post("/v1/connectors", json=BODY)).json()

    changed = await client.put(f"/v1/connectors/{created['id']}", json={"name": "renamed", "domains": [], "enabled": False})

    assert changed.status_code == 200 and changed.json()["webhook_hint"] == "1234" and changed.json()["enabled"] is False
    assert (await client.put("/v1/connectors/nope", json={"name": "x", "domains": [], "enabled": True})).status_code == 404


async def test_delete_is_a_204_and_then_a_404(client):
    created = (await client.post("/v1/connectors", json=BODY)).json()

    first = await client.delete(f"/v1/connectors/{created['id']}")
    second = await client.delete(f"/v1/connectors/{created['id']}")

    assert (first.status_code, first.content, second.status_code) == (204, b"", 404)


async def test_a_person_who_may_not_change_connectors_can_read_and_is_refused_with_a_403(client, monkeypatch):
    created = (await client.post("/v1/connectors", json=BODY)).json()
    monkeypatch.setattr(connectors, "CONNECTORS_ADMINS", frozenset({"someone-else"}))

    listed = (await client.get("/v1/connectors")).json()
    assert listed["can_edit"] is False and len(listed["connectors"]) == 1
    assert (await client.post("/v1/connectors", json=BODY)).status_code == 403
    assert (await client.put(f"/v1/connectors/{created['id']}", json={"name": "x", "domains": [], "enabled": True})).status_code == 403
    assert (await client.delete(f"/v1/connectors/{created['id']}")).status_code == 403
    assert (await client.post(f"/v1/connectors/{created['id']}/test")).status_code == 403


async def test_a_test_message_reports_delivery_and_says_why_it_failed_without_the_url(client, sink):
    created = (await client.post("/v1/connectors", json=BODY)).json()

    ok = await client.post(f"/v1/connectors/{created['id']}/test")
    assert ok.json() == {"delivered": True, "detail": None} and len(sink.sent) == 1

    sink.refuse[URL] = "Slack answered 404"
    failed = await client.post(f"/v1/connectors/{created['id']}/test")
    assert failed.status_code == 200 and failed.json() == {"delivered": False, "detail": "Slack answered 404"}
    assert (await client.post("/v1/connectors/nope/test")).status_code == 404
