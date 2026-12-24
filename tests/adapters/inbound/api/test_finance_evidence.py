"""`GET /v1/finance/holds/{invoice_id}/evidence` (app/adapters/inbound/api/routers/finance.py): the team reads the evidence record of a hold as a page, a CSV or text. What matters here is who may,
what each form carries, that another tenant's hold is not found, and the headers that keep a page of other people's text from running anything. The record's content is
`tests/domains/finance/test_hold_evidence.py`."""
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import finance as router
from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.ports import action_store, callback_store, ledger_store
from app.ports.outbound.mail import mail_store
from tests.conftest import TEST_CTX
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore

EMAIL_AT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
FIRST_LOAD = datetime(2026, 9, 1, tzinfo=UTC)
STAFF = {"tenant": "ecorp", "principal": "maya", "claims": {"roles": ["staff"]}}
CUSTOMER = {"tenant": "ecorp", "principal": "cust-1", "claims": {"roles": ["customer"]}}


@pytest.fixture
async def world():
    mailbox, callbacks = InMemoryMailStore(), InMemoryCallbackStore()
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="billing@umbrella.example", received_at=EMAIL_AT)
    with ledger_store.overriding(InMemoryLedgerStore.seeded("ecorp")), action_store.overriding(InMemoryActionStore()), callback_store.overriding(callbacks), mail_store.overriding(mailbox):
        await callbacks.import_contacts("ecorp", {"umbrella": [("phone", "5550100")]}, FIRST_LOAD)
        yield callbacks


def app_for(ctx):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: ctx
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def hold() -> None:
    out = await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")
    assert out.status == "recorded", out.why


async def test_staff_read_the_page_by_default_with_headers_that_stop_anything_in_it_from_running(world):
    await hold()

    async with app_for(TEST_CTX) as http:
        response = await http.get("/v1/finance/holds/ERP-9/evidence")

    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert response.headers["content-security-policy"] == "default-src 'none'; style-src 'unsafe-inline'"
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
    assert "Hold evidence" in response.text and "OPEN. No callback is recorded" in response.text


async def test_the_csv_is_an_attachment_named_after_the_invoice_and_the_text_form_is_plain_lines(world):
    await hold()

    async with app_for(TEST_CTX) as http:
        csv_response = await http.get("/v1/finance/holds/ERP-9/evidence", params={"format": "csv"})
        text_response = await http.get("/v1/finance/holds/ERP-9/evidence", params={"format": "text"})

    assert csv_response.headers["content-type"].startswith("text/csv") and csv_response.headers["content-disposition"] == 'attachment; filename="hold-evidence-ERP-9.csv"'
    assert csv_response.text.splitlines()[0] == "hold,invoice,vendor,when,event,by,detail"
    assert text_response.headers["content-type"].startswith("text/plain") and text_response.text.startswith("Hold #1 on invoice")


async def test_a_format_it_does_not_offer_is_refused_and_an_odd_invoice_id_cannot_reach_the_file_name(world):
    await hold()

    async with app_for(TEST_CTX) as http:
        pdf = await http.get("/v1/finance/holds/ERP-9/evidence", params={"format": "pdf"})
        odd = await http.get('/v1/finance/holds/ERP%22%3B%20x/evidence', params={"format": "csv"})

    assert pdf.status_code == 422
    assert odd.status_code == 404, "no hold on that invoice: the id is only looked up, never echoed into a header"
    assert "content-disposition" not in odd.headers


async def test_an_invoice_that_was_never_held_is_not_found(world):
    async with app_for(TEST_CTX) as http:
        response = await http.get("/v1/finance/holds/ERP-1/evidence")

    assert response.status_code == 404 and "No hold was ever recorded on invoice ERP-1" in response.json()["detail"]


async def test_another_tenants_hold_is_not_found_by_this_tenant(world):
    await action_store.get().record_action("other", "controller", "hold_payment", "ERP-9", "bank_details_changed", Decimal("100.00"), "EUR", "hold_payment:ERP-9", "call-other", "mail:VB-1")

    async with app_for(TEST_CTX) as http:
        response = await http.get("/v1/finance/holds/ERP-9/evidence")

    assert response.status_code == 404


async def test_a_deployment_that_does_not_show_the_finance_domain_answers_not_found(world, monkeypatch):
    await hold()
    monkeypatch.setattr(settings, "enabled_domains", "ecorp")

    async with app_for(TEST_CTX) as http:
        response = await http.get("/v1/finance/holds/ERP-9/evidence")

    assert response.status_code == 404 and "not enabled" in response.json()["detail"]


async def test_a_customer_of_the_tenant_is_refused_and_a_person_with_a_staff_role_is_not(world, monkeypatch):
    await hold()
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "staff_roles", "staff")
    app = FastAPI()
    app.include_router(router.router)
    current = {"ctx": CUSTOMER}
    app.dependency_overrides[deps.get_ctx] = lambda: current["ctx"]

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        refused = await http.get("/v1/finance/holds/ERP-9/evidence")
        current["ctx"] = STAFF
        allowed = await http.get("/v1/finance/holds/ERP-9/evidence")

    assert refused.status_code == 403 and allowed.status_code == 200
