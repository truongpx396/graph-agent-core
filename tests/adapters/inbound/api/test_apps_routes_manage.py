"""`/v1/apps/connections/{id}` (specs/038 contracts/http-api.md "Managing"): what each route answers. Whose account it is, the revoke and the rest are the
package's (packages/connections/tests/test_manage.py); this runs them through the real routes with its in-memory store."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import apps as router
from tests.conftest import TEST_CTX
from tests.connections.memory_world import configure, connect

ME = {"tenant": TEST_CTX["tenant"], "owner": TEST_CTX["principal"]}


@pytest.fixture
def rows(monkeypatch):
    return configure(monkeypatch, httpx.MockTransport(lambda request: httpx.Response(200)))[0]


@pytest.fixture
async def client(rows):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://api.example.com") as http:
        yield http


async def test_renaming_and_choosing_answer_the_account(client, rows):
    await connect(rows, **ME, account="one@example.com")
    second = await connect(rows, **ME, account="two@example.com", in_use=False)

    changed = await client.patch(f"/v1/apps/connections/{second.id}", json={"label": "Work", "in_use": True})
    assert changed.status_code == 200 and (changed.json()["name"], changed.json()["in_use"]) == ("Work", True)
    back = await client.patch(f"/v1/apps/connections/{second.id}", json={"label": None})
    assert (back.json()["name"], back.json()["label"]) == ("two@example.com", None)


@pytest.mark.parametrize("body", [{}, {"in_use": False}, {"in_use": None}, {"label": "   "}, {"label": "x" * 61}, {"label": "x" * 500}])
async def test_a_change_that_says_nothing_or_too_much_is_422(client, rows, body):
    account = await connect(rows, **ME)

    assert (await client.patch(f"/v1/apps/connections/{account.id}", json=body)).status_code == 422
    assert rows.rows[account.id]["label"] is None and rows.rows[account.id]["in_use"]


async def test_disconnecting_says_what_the_provider_did(client, rows):
    account = await connect(rows, **ME)
    await connect(rows, **ME, app="teamonly", scope="team")

    kept = await client.delete(f"/v1/apps/connections/{account.id}")
    assert kept.status_code == 200 and kept.json() == {"revoked_at_provider": None, "still_used": True}
    alone = await connect(rows, **ME, account="other@example.com")
    assert (await client.delete(f"/v1/apps/connections/{alone.id}")).json() == {"revoked_at_provider": True, "still_used": False}


async def test_reconnecting_answers_the_sign_in_page_with_the_flow_cookie(client, rows):
    account = await connect(rows, **ME)

    started = await client.post(f"/v1/apps/connections/{account.id}/reconnect", json={"return_to": "/#/apps/mail"})

    assert started.status_code == 200 and started.json()["authorize_url"].startswith("https://accounts.google.com/")
    assert "ca_flow=" in started.headers["set-cookie"] and "HttpOnly" in started.headers["set-cookie"]
    assert (await client.post(f"/v1/apps/connections/{account.id}/reconnect", json={"return_to": "https://evil.example"})).status_code == 422


async def test_an_account_that_is_not_the_callers_is_the_same_404_as_none(client, rows):
    theirs = await connect(rows, tenant=ME["tenant"], owner="somebody-else")
    answers = []
    for connection_id in (theirs.id, "00000000-0000-0000-0000-000000000000", "not-an-id"):
        path = f"/v1/apps/connections/{connection_id}"
        answers += [await client.patch(path, json={"label": "Mine"}), await client.delete(path), await client.post(f"{path}/reconnect", json={})]

    assert {(answer.status_code, answer.text) for answer in answers} == {(404, answers[0].text)}
    assert list(rows.rows) == [theirs.id]
