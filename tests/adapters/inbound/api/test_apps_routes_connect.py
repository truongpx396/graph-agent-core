"""`/v1/apps`, connecting (specs/038 contracts/http-api.md "Connecting"): the flow cookie's attributes, the callback's 303 and its cleared cookie,
the refusals' statuses, and a secret app's 201. The flows themselves are the package's (packages/connections/tests/test_flows_*.py); this runs
them through the real routes with the package's in-memory store."""
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import apps as router
from connected_apps import host
from connected_apps.providers import (
    CHECK_SECRET,
    IDENTIFY,
    AccountInfo,
    SecretRefusedError,
)
from tests.conftest import TEST_CTX
from tests.connections.memory_world import configure

# Fake, assembled at run time: a whole token-shaped literal trips the host's secret scanning.
TOKEN_RESPONSE = {"access_token": "ya29" + ".a0fakeaccess0123456789", "refresh_token": "1/" + "/0gfakerefresh0123456789abcdef", "expires_in": 3600}
BOT_TOKEN = "123456789" + ":AAHgoodbottokenabcdefghijklmnopqrstu"


@pytest.fixture
def world(monkeypatch):
    async def identify(tokens, transport, timeout):
        return AccountInfo("sub-1", "lan@example.com", ("mail.read",), tokens["refresh_token"], tokens["access_token"], datetime.now(UTC))

    async def check(secret, transport, timeout):
        if secret != BOT_TOKEN:
            raise SecretRefusedError("Telegram did not accept this bot token.")
        return AccountInfo("bot-1", "@helper_bot", (), secret)

    monkeypatch.setitem(IDENTIFY, "mail", identify)
    monkeypatch.setitem(CHECK_SECRET, "bot", check)
    return configure(monkeypatch, httpx.MockTransport(lambda request: httpx.Response(200, json=TOKEN_RESPONSE)))


@pytest.fixture
async def client(world):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://api.example.com") as http:
        yield http


async def test_starting_answers_the_sign_in_page_and_sets_the_flow_cookie_with_every_attribute(client):
    response = await client.post("/v1/apps/mail/connections", json={"scope": "personal", "return_to": "/#/apps/mail"})

    assert response.status_code == 200
    assert response.json()["authorize_url"].startswith("https://accounts.google.com/")
    cookie = response.headers["set-cookie"]
    for attribute in ("ca_flow=", "HttpOnly", "Secure", "SameSite=lax", "Path=/v1/apps/oauth/", "Max-Age=600"):
        assert attribute.lower() in cookie.lower(), f"{attribute} missing from {cookie}"


async def test_the_callback_in_the_same_browser_stores_the_account_and_comes_back_with_its_name(client, world):
    rows, _ = world
    start = await client.post("/v1/apps/mail/connections", json={"scope": "personal", "return_to": "/#/apps/mail"})
    state = parse_qs(urlsplit(start.json()["authorize_url"]).query)["state"][0]

    back = await client.get("/v1/apps/oauth/callback", params={"state": state, "code": "the-code"})

    assert back.status_code == 303 and back.headers["location"] == "/#/apps/mail?connected=mail"
    assert 'ca_flow=""' in back.headers["set-cookie"] and "max-age=0" in back.headers["set-cookie"].lower()
    (row,) = rows.rows.values()
    assert (row["tenant"], row["owner"]) == (TEST_CTX["tenant"], TEST_CTX["principal"])


async def test_the_callback_from_another_browser_stores_nothing(client, world):
    rows, _ = world
    start = await client.post("/v1/apps/mail/connections", json={"scope": "personal", "return_to": "/#/apps/mail"})
    state = parse_qs(urlsplit(start.json()["authorize_url"]).query)["state"][0]
    client.cookies.clear()

    back = await client.get("/v1/apps/oauth/callback", params={"state": state, "code": "c"})

    assert back.status_code == 303 and back.headers["location"] == "/#/apps/mail?connect_error=browser_mismatch"
    assert rows.rows == {}


async def test_a_callback_with_no_flow_needs_no_identity_and_says_expired(world):
    # `world` binds the in-memory flow store: without it the route reached the real one (Redis) and passed only on a machine running it.
    app = FastAPI()
    app.include_router(router.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://api.example.com") as http:
        back = await http.get("/v1/apps/oauth/callback", params={"state": "never-issued"})

    assert back.status_code == 303 and back.headers["location"] == "/#/apps?connect_error=expired"


@pytest.mark.parametrize(
    ("app_id", "body", "status"),
    [
        ("mail", {"scope": "team", "return_to": "/#/apps"}, 403),
        ("teamonly", {"scope": "personal", "return_to": "/#/apps"}, 409),
        ("mail", {"scope": "personal", "return_to": "https://evil.example"}, 422),
        ("nope", {"scope": "personal"}, 404),
        ("mail", {"scope": "everyone"}, 422),
    ],
)
async def test_each_refusal_has_its_status_and_sets_no_cookie(client, monkeypatch, app_id, body, status):
    monkeypatch.setattr(router.apps, "CONNECTORS_ADMINS", frozenset({"someone-else"}))

    response = await client.post(f"/v1/apps/{app_id}/connections", json=body)

    assert response.status_code == status and "set-cookie" not in response.headers


async def test_an_app_not_set_up_is_409(client):
    settings = host.settings()
    host.configure(source=host._current().source, flows=host.flows(), settings=settings.model_copy(update={"google_oauth_client_id": ""}))

    assert (await client.post("/v1/apps/mail/connections", json={"scope": "personal"})).status_code == 409


async def test_a_secret_app_answers_201_with_the_account_and_never_the_secret(client, world):
    rows, _ = world
    secret = BOT_TOKEN

    response = await client.post("/v1/apps/bot/connections", json={"scope": "personal", "secret": secret})

    assert response.status_code == 201 and response.json()["name"] == "@helper_bot" and response.json()["in_use"] is True
    assert secret not in response.text and "set-cookie" not in response.headers
    assert len(rows.rows) == 1


async def test_a_refused_secret_is_422_in_the_apps_words_and_stores_nothing(client, world):
    rows, _ = world

    response = await client.post("/v1/apps/bot/connections", json={"scope": "personal", "secret": "123:nope"})

    assert response.status_code == 422 and response.json()["detail"] == "Telegram did not accept this bot token."
    assert rows.rows == {}


async def test_a_sign_in_that_gave_two_accounts_lists_them_and_connects_the_one_picked(client, monkeypatch):
    async def two(tokens, transport, timeout):
        return tuple(AccountInfo(f"7/{one}", one, ("mail.read",), "token") for one in ("Shop", "Cafe"))

    monkeypatch.setitem(IDENTIFY, "mail", two)
    started = await client.post("/v1/apps/mail/connections", json={"scope": "personal", "return_to": "/#/apps/mail"})
    state = parse_qs(urlsplit(started.json()["authorize_url"]).query)["state"][0]
    back = await client.get("/v1/apps/oauth/callback", params={"state": state, "code": "c"})
    outcome = parse_qs(back.headers["location"].partition("?")[2])
    path = f"/v1/apps/mail/choices/{outcome['choose'][0]}"

    assert outcome["app"] == ["mail"] and "connected" not in outcome
    assert (await client.get(path)).json() == {"accounts": [{"id": "7/Shop", "name": "Shop"}, {"id": "7/Cafe", "name": "Cafe"}]}
    assert (await client.get(path.replace("/mail/", "/bot/"))).status_code == 404
    assert (await client.post(path, json={"account_id": "7/Other"})).status_code == 404
    picked = await client.post(path, json={"account_id": "7/Cafe"})
    assert (picked.status_code, picked.json()["name"], picked.json()["in_use"]) == (201, "Cafe", True)
    assert (await client.post(path, json={"account_id": "7/Shop"})).status_code == 404 and (await client.get(path)).status_code == 404
