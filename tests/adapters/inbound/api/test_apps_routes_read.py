"""`/v1/apps`, reading (specs/038 contracts/http-api.md): who may call it, what reaches the package, the 404, and the logo's headers. The counts
and filters themselves are the package's (packages/connections/tests/test_http_read.py)."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import apps as router
from app.connections_integration import http as apps
from connected_apps import http as package_http
from tests.conftest import TEST_CTX

NOW = "2026-12-26T00:00:00Z"


class _Recorder:
    def __init__(self):
        self.identities = []

    async def list_apps(self, identity, *, q, category, tab):
        self.identities.append(identity)
        self.args = {"q": q, "category": category, "tab": tab}
        return package_http.AppList(
            counts={"all": 1, "connected": 0, "shared": 0},
            categories=(package_http.Category("communication", "Communication", 1),),
            apps=(package_http.AppSummary("mail", "Mail", "communication", "/v1/apps/mail/logo", 2, True, 0, ("personal", "team")),),
        )

    async def app_detail(self, identity, app_id):
        self.identities.append(identity)
        if app_id != "mail":
            raise package_http.AppNotOfferedError(app_id)
        account = package_http.Account("c1", "Work", "lan@example.com", "Work", "active", True, NOW, None, ("mail.send",), ("Send",))
        tool = package_http.ToolView("MAIL_SEND", "Send", "Send one.", "outward", True, (package_http.Argument("to", "array<email>", True, ""),))
        return package_http.AppDetail(
            id="mail", name="Mail", category="communication", description="Email.", logo_url="/v1/apps/mail/logo", configured=True, method="oauth2",
            secret_label=None, secret_help=None, scopes_allowed=("personal", "team"), can_manage_team=identity.can_manage_team,
            yours=(account,), team=(), tools=(tool,),
        )


@pytest.fixture
def recorder(monkeypatch):
    recorded = _Recorder()
    monkeypatch.setattr(package_http, "list_apps", recorded.list_apps)
    monkeypatch.setattr(package_http, "app_detail", recorded.app_detail)
    return recorded


def _app(ctx_dependency=None) -> FastAPI:
    app = FastAPI()
    app.include_router(router.router)
    if ctx_dependency is not None:
        app.dependency_overrides[deps.get_ctx] = ctx_dependency
    return app


@pytest.fixture
async def client(recorder):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(lambda: TEST_CTX)), base_url="http://test") as http:
        yield http


async def test_the_catalog_reaches_the_package_with_the_verified_identity_and_the_filters(client, recorder):
    response = await client.get("/v1/apps", params={"q": "mail", "category": "communication", "tab": "connected"})

    assert response.status_code == 200
    assert response.json()["apps"][0] == {
        "id": "mail", "name": "Mail", "category": "communication", "logo_url": "/v1/apps/mail/logo", "tool_count": 2, "configured": True,
        "active_connections": 0, "scopes_allowed": ["personal", "team"],
    }
    assert response.json()["counts"] == {"all": 1, "connected": 0, "shared": 0}
    assert recorder.args == {"q": "mail", "category": "communication", "tab": "connected"}
    (identity,) = recorder.identities
    assert (identity.tenant, identity.principal) == (TEST_CTX["tenant"], TEST_CTX["principal"])


@pytest.mark.parametrize("params", [{"q": "x" * 101}, {"tab": "everyone"}, {"category": "c" * 41}])
async def test_a_query_out_of_bounds_is_refused_before_the_package(client, recorder, params):
    assert (await client.get("/v1/apps", params=params)).status_code == 422
    assert recorder.identities == []


async def test_an_apps_page_groups_the_accounts_and_lists_the_tools(client):
    response = await client.get("/v1/apps/mail")

    body = response.json()
    assert response.status_code == 200
    assert [a["name"] for a in body["accounts"]["yours"]] == ["Work"] and body["accounts"]["team"] == []
    assert body["tools"][0]["tool_id"] == "MAIL_SEND" and body["tools"][0]["asks_first"] is True
    assert body["tools"][0]["arguments"] == [{"name": "to", "type": "array<email>", "required": True, "description": ""}]


@pytest.mark.parametrize("app_id", ["nope", "zz"])
async def test_an_app_not_offered_is_404(client, app_id):
    assert (await client.get(f"/v1/apps/{app_id}")).status_code == 404


@pytest.mark.parametrize("app_id", ["Mail", "a", "mail.svg", "x" * 40])
async def test_an_id_not_shaped_like_one_is_refused_by_the_route(client, recorder, app_id):
    assert (await client.get(f"/v1/apps/{app_id}")).status_code == 422
    assert recorder.identities == []


async def test_team_management_follows_connectors_admins(client, monkeypatch):
    monkeypatch.setattr(apps, "CONNECTORS_ADMINS", frozenset({"someone-else"}))
    assert (await client.get("/v1/apps/mail")).json()["can_manage_team"] is False
    monkeypatch.setattr(apps, "CONNECTORS_ADMINS", frozenset())
    assert (await client.get("/v1/apps/mail")).json()["can_manage_team"] is True


async def test_without_an_identity_nothing_reaches_the_package(recorder, monkeypatch):
    """Header mode, as the hermetic suite runs; identity mode's 401 is get_ctx's own (tests/adapters/inbound/api/test_identity_headers.py)."""
    monkeypatch.setattr(deps.settings, "auth_mode", "headers")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://test") as http:
        response = await http.get("/v1/apps")

    assert response.status_code == 422 and "x-tenant-id" in response.text
    assert recorder.identities == []


async def test_a_person_who_is_not_staff_is_refused(recorder, monkeypatch):
    monkeypatch.setattr(deps, "is_staff", lambda ctx, settings: False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(lambda: TEST_CTX)), base_url="http://test") as http:
        assert (await http.get("/v1/apps")).status_code == 403
        assert (await http.get("/v1/apps/mail")).status_code == 403
    assert recorder.identities == []


async def test_the_logo_needs_no_identity_and_cannot_run_script():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app()), base_url="http://test") as http:
        response = await http.get("/v1/apps/gmail/logo")

    assert response.status_code == 200 and response.headers["content-type"] == "image/svg+xml"
    assert response.text.startswith("<svg")
    assert "sandbox" in response.headers["content-security-policy"] and response.headers["x-content-type-options"] == "nosniff"
    assert "max-age=86400" in response.headers["cache-control"]
