"""The OAuth connect flow (specs/038 US2; research.md R5, R7) against a recorded provider: PKCE, the flow bound to the browser that started
it, single use, and nothing stored on any failure."""
import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps import flows, host
from connected_apps.host import Identity
from connected_apps.providers import IDENTIFY, AccountInfo
from connected_apps.vault import Vault
from tests import memory

LAN = Identity(tenant="t1", principal="lan", can_manage_team=False)
ADMIN = Identity(tenant="t1", principal="admin", can_manage_team=True)


class Provider:
    """Google's token endpoint as the flow sees it: records what it was sent."""

    def __init__(self, status: int = 200):
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "invalid_grant", "error_description": f"bad code {memory.GOOGLE_REFRESH}"})
        return httpx.Response(200, json={"access_token": memory.GOOGLE_ACCESS, "refresh_token": memory.GOOGLE_REFRESH, "expires_in": 3599, "scope": "mail.read mail.send"})


@pytest.fixture
def provider():
    return Provider()


@pytest.fixture
def world(monkeypatch, provider):
    async def identify(tokens, transport, timeout):
        return AccountInfo("sub-123", "lan@example.com", tuple(tokens["scope"].split()), tokens["refresh_token"], tokens["access_token"],
                           datetime.now(UTC) + timedelta(seconds=tokens["expires_in"]))

    monkeypatch.setitem(IDENTIFY, "mail", identify)
    return memory.configure(monkeypatch, transport=httpx.MockTransport(provider))


async def started(identity=LAN, scope="personal", return_to="/#/apps/mail"):
    start = await flows.start_connect(identity, "mail", scope, return_to)
    return start, parse_qs(urlsplit(start.authorize_url).query)


async def test_the_authorize_url_asks_for_this_apps_scopes_with_pkce_and_a_random_state(world):
    _, stored = world
    start, params = await started()

    assert start.authorize_url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert params["scope"] == ["mail.read mail.send"] and params["client_id"] == ["client-id"]
    assert params["redirect_uri"] == ["https://api.example.com/v1/apps/oauth/callback"]
    assert params["code_challenge_method"] == ["S256"] and params["access_type"] == ["offline"]
    record = json.loads(stored.values[params["state"][0]])
    verifier_hash = base64.urlsafe_b64encode(hashlib.sha256(record["verifier"].encode()).digest()).rstrip(b"=").decode()
    assert params["code_challenge"] == [verifier_hash]
    assert record["cookie_hash"] == hashlib.sha256(start.cookie.encode()).hexdigest() and start.cookie not in json.dumps(record)
    assert stored.ttls[params["state"][0]] == 600 and start.cookie_max_age == 600
    assert (record["tenant"], record["principal"], record["scope"], record["return_to"]) == ("t1", "lan", "personal", "/#/apps/mail")
    assert len(params["state"][0]) >= 40 and params["state"] != (await started())[1]["state"]


async def test_the_callback_with_the_right_cookie_stores_the_account_sealed_and_in_use(world, provider):
    rows, _ = world
    start, params = await started()

    done = await flows.complete_connect({"state": params["state"][0], "code": "the-code"}, start.cookie)

    assert done.error is None and done.redirect() == "/#/apps/mail?connected=mail"
    (row,) = rows.rows.values()
    assert (row["tenant"], row["owner"], row["scope"], row["provider_account_id"], row["in_use"]) == ("t1", "lan", "personal", "sub-123", True)
    assert memory.GOOGLE_REFRESH.encode() not in row["sealed_secret"] and memory.GOOGLE_ACCESS.encode() not in row["sealed_access_token"]
    assert Vault.from_settings(host.settings()).open(row["sealed_secret"])[0] == memory.GOOGLE_REFRESH
    form = parse_qs(provider.requests[0].content.decode())
    assert form["code"] == ["the-code"] and form["grant_type"] == ["authorization_code"] and "code_verifier" in form
    assert [e["kind"] for e in rows.events] == ["connected"]


async def test_the_same_account_again_is_a_reconnect_of_the_same_row(world):
    rows, _ = world
    for _ in range(2):
        start, params = await started()
        await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)

    assert len(rows.rows) == 1 and [e["kind"] for e in rows.events] == ["connected", "reconnected"]


async def test_a_second_account_is_stored_but_the_first_stays_in_use(world, monkeypatch):
    rows, _ = world
    start, params = await started()
    await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)

    async def other(tokens, transport, timeout):
        return AccountInfo("sub-456", "lan.personal@example.com", ("mail.read",), "1//" + "r" * 30)

    monkeypatch.setitem(IDENTIFY, "mail", other)
    start, params = await started()
    await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)

    assert {r["provider_account_id"]: r["in_use"] for r in rows.rows.values()} == {"sub-123": True, "sub-456": False}


@pytest.mark.parametrize("cookie", [None, "", "someone-elses-cookie"])
async def test_a_callback_from_another_browser_stores_nothing(world, cookie):
    rows, _ = world
    _, params = await started()

    done = await flows.complete_connect({"state": params["state"][0], "code": "c"}, cookie)

    assert done.error == "browser_mismatch" and done.redirect() == "/#/apps/mail?connect_error=browser_mismatch"
    assert rows.rows == {}


async def test_a_flow_is_used_once(world):
    rows, _ = world
    start, params = await started()
    await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)

    replay = await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)

    assert replay.error == "expired" and replay.return_to == flows.DEFAULT_RETURN and len(rows.rows) == 1


@pytest.mark.parametrize("query", [{}, {"state": "never-issued", "code": "c"}])
async def test_an_unknown_state_is_expired(world, query):
    assert (await flows.complete_connect(query, "x")).error == "expired"


async def test_a_flow_past_its_time_is_expired_even_if_the_store_kept_it(world):
    rows, stored = world
    start, params = await started()
    state = params["state"][0]
    record = json.loads(stored.values[state])
    record["created_at"] = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
    stored.values[state] = json.dumps(record)

    assert (await flows.complete_connect({"state": state, "code": "c"}, start.cookie)).error == "expired"
    assert rows.rows == {}


@pytest.mark.parametrize(("error", "kind"), [("access_denied", "denied"), ("server_error", "provider_error")])
async def test_the_providers_refusal_is_said_by_kind_and_stores_nothing(world, error, kind):
    rows, _ = world
    start, params = await started()

    assert (await flows.complete_connect({"state": params["state"][0], "error": error}, start.cookie)).error == kind
    assert rows.rows == {}


async def test_a_refused_code_exchange_stores_nothing(world, provider):
    rows, _ = world
    provider.status = 400
    start, params = await started()

    assert (await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)).error == "provider_error"
    assert rows.rows == {}


async def test_an_app_with_no_way_to_identify_the_account_stores_nothing(world, monkeypatch):
    rows, _ = world
    monkeypatch.delitem(IDENTIFY, "mail")
    start, params = await started()

    assert (await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)).error == "provider_error"
    assert rows.rows == {}


@pytest.mark.parametrize("return_to", ["https://evil.example/", "//evil.example/x", "/\\evil.example", "apps", "/a b", ""])
async def test_return_to_must_be_a_path_on_this_site(world, return_to):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(LAN, "mail", "personal", return_to)
    assert refused.value.status == 422


async def test_a_team_connection_needs_someone_who_may_manage_the_team(world):
    rows, _ = world
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(LAN, "mail", "team", "/#/apps/mail")
    assert refused.value.status == 403

    start, params = await started(identity=ADMIN, scope="team")
    await flows.complete_connect({"state": params["state"][0], "code": "c"}, start.cookie)
    (row,) = rows.rows.values()
    assert (row["scope"], row["owner"], row["created_by"], row["in_use"]) == ("team", None, "admin", True)


async def test_a_system_run_cannot_connect(world):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(Identity("t1", "svc", can_manage_team=True, system_run=True), "mail", "team", "/#/apps")
    assert refused.value.status == 403


@pytest.mark.parametrize(("app", "scope", "status"), [("teamonly", "personal", 409), ("bot", "personal", 409)])
async def test_a_scope_the_app_does_not_allow_or_the_wrong_method_is_409(world, app, scope, status):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(LAN, app, scope, "/#/apps")
    assert refused.value.status == status


async def test_an_app_not_set_up_is_409(monkeypatch):
    memory.configure(monkeypatch, google_oauth_client_secret="")
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.start_connect(LAN, "mail", "personal", "/#/apps")
    assert refused.value.status == 409


@pytest.mark.parametrize(
    ("return_to", "expected"),
    [("/#/apps/mail", "/#/apps/mail?connected=mail"), ("/#/apps?tab=connected", "/#/apps?tab=connected&connected=mail"), ("/apps", "/apps?connected=mail")],
)
def test_the_outcome_goes_in_the_fragment_when_there_is_one(return_to, expected):
    assert flows.Completed(return_to, "mail", None).redirect() == expected
