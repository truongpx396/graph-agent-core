"""Who may open which domain, at the door of the API (docs/ACCESS_PATTERNS.md 172).

`X-Domain` was a choice of agent. With a customer-facing domain in the registry it is also a boundary, so a customer who names a team domain is answered exactly as for one that
does not exist, and the runtime card lists only what the caller may open. The identity is installed through the dependency (identity mode, as in production) so the test
chooses the roles, which a header never can."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import connectors, discovery, usage
from app.core import metrics
from app.core.config import settings
from app.domains.registry import DOMAINS
from tests.conftest import metric_value

STAFF = {"tenant": "acme", "principal": "maya", "claims": {"roles": ["staff"]}}
CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": ["customer"]}}
PLATFORM_USER = {"tenant": "paperclip~acme", "principal": "paperclip~u1", "claims": {}}
TEAM_DOMAINS = sorted(name for name, (manifest, _) in DOMAINS.items() if manifest.audience == "staff")


@pytest.fixture(autouse=True)
def identity_mode_with_a_staff_role(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "staff_roles", "staff")


@pytest.mark.parametrize("domain", TEAM_DOMAINS)
async def test_a_customer_naming_a_team_domain_is_answered_as_for_an_unknown_one(domain):
    with pytest.raises(HTTPException) as refused:
        await deps.get_domain(domain, CUSTOMER)
    with pytest.raises(HTTPException) as unknown:
        await deps.get_domain("no-such-domain", CUSTOMER)

    assert refused.value.status_code == unknown.value.status_code == 422
    refusal, unknown_domain = (e.value.detail.split(" — ", 1) for e in (refused, unknown))
    assert refusal == [f"Unknown X-Domain {domain!r}", "must be one of: support-public"]
    assert unknown_domain[1] == refusal[1], "the refusal must not tell a customer the domain exists: it lists what they may open and nothing else"


async def test_the_customer_can_open_the_customer_facing_domain_and_only_that():
    assert await deps.get_domain("support-public", CUSTOMER) == "support-public"
    assert deps.openable_domains(CUSTOMER) == ["support-public"]


async def test_a_staff_member_opens_every_domain():
    assert deps.openable_domains(STAFF) == list(DOMAINS)
    for domain in DOMAINS:
        assert await deps.get_domain(domain, STAFF) == domain


async def test_a_refused_domain_is_counted_and_an_allowed_one_is_not():
    before = metric_value(metrics.agent_domain_access_total, audience="staff", outcome="denied")

    with pytest.raises(HTTPException):
        await deps.get_domain("ecorp", CUSTOMER)
    await deps.get_domain("support-public", CUSTOMER)
    await deps.get_domain("ecorp", STAFF)

    assert metric_value(metrics.agent_domain_access_total, audience="staff", outcome="denied") == before + 1


async def test_a_deployment_that_names_no_staff_role_behaves_as_it_did_before_customers(monkeypatch):
    monkeypatch.setattr(settings, "staff_roles", "")

    assert await deps.get_domain("ecorp", CUSTOMER) == "ecorp"


async def test_header_mode_and_a_registered_platforms_user_are_not_gated_here(monkeypatch):
    assert await deps.get_domain("ecorp", PLATFORM_USER) == "ecorp"
    monkeypatch.setattr(settings, "auth_mode", "headers")

    assert await deps.get_domain("ecorp", {"tenant": "t", "principal": "p", "claims": {}}) == "ecorp"


def _client(who):
    app = FastAPI()
    app.include_router(discovery.router)
    app.include_router(connectors.router)
    app.include_router(usage.router)
    app.dependency_overrides[deps.get_ctx] = lambda: who["ctx"]
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def caller():
    who = {"ctx": CUSTOMER}
    who["client"] = _client(who)
    return who


def test_a_customers_runtime_card_lists_only_the_customer_facing_agent(caller):
    card = caller["client"].get("/v1/runtime").json()

    assert [(a["id"], a["audience"]) for a in card["agents"]] == [("support-public", "public")]
    assert {t["name"] for t in card["agents"][0]["tools"]} == {"skill_search", "use_skill", "search_docs", "ask_clarification", "check_ticket_status", "list_my_tickets", "open_ticket", "add_ticket_comment"}


def test_a_staff_members_card_lists_every_agent_with_its_audience(caller):
    caller["ctx"] = STAFF

    agents = {a["id"]: a["audience"] for a in caller["client"].get("/v1/runtime").json()["agents"]}

    assert agents == {name: manifest.audience for name, (manifest, _) in DOMAINS.items()}
    assert agents["support-public"] == "public" and agents["support"] == "staff"


@pytest.mark.parametrize(("method", "path"), [("get", "/usage"), ("get", "/v1/connectors"), ("post", "/v1/connectors/x/test"), ("delete", "/v1/connectors/x")])
def test_the_routes_about_the_tenant_refuse_a_customer_before_reading_anything(caller, method, path):
    response = getattr(caller["client"], method)(path)

    assert response.status_code == 403 and response.json()["detail"] == "This assistant is for the team."


def test_every_route_about_the_tenant_goes_through_the_staff_check():
    """A route added to these routers with `get_ctx` instead would be open to a customer: this lists the ones that carry the check."""
    for router in (connectors.router, usage.router):
        for route in router.routes:
            assert any(d.call is deps.get_staff_ctx for d in route.dependant.dependencies), route.path


async def test_a_domain_the_deployment_does_not_enable_is_not_there_for_anyone(monkeypatch):
    """`ENABLED_DOMAINS=finance`: the finance demo shows one assistant, and an `X-Domain` naming an example one is answered as for an unknown domain, whoever asks."""
    monkeypatch.setattr(settings, "enabled_domains", "finance")

    assert deps.openable_domains(STAFF) == ["finance"]
    assert await deps.get_domain("finance", STAFF) == "finance"
    with pytest.raises(HTTPException) as refused:
        await deps.get_domain("ecorp", STAFF)
    assert refused.value.status_code == 422 and refused.value.detail.endswith("must be one of: finance")


def test_the_runtime_card_lists_only_the_enabled_domains(caller, monkeypatch):
    caller["ctx"] = STAFF
    monkeypatch.setattr(settings, "enabled_domains", "finance, ops")

    assert {
        a["id"] for a in caller["client"].get("/v1/runtime").json()["agents"]
    } == {"finance", "ops"}


def test_a_customer_still_sees_only_what_is_both_enabled_and_theirs(caller, monkeypatch):
    monkeypatch.setattr(settings, "enabled_domains", "finance")

    assert caller["client"].get("/v1/runtime").json()["agents"] == []
