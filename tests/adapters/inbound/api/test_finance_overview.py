"""`GET /v1/finance/overview` (app/adapters/inbound/api/routers/finance.py): the team reads the open holds, the last run and the month's bank check as JSON. What matters here is who may, that
money stays a string, that an empty tenant gets nulls and not zeros, and that another tenant's records are not shown. What each part says is `tests/domains/finance/test_overview.py`."""
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import finance as router
from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.ports import (
    action_store,
    callback_store,
    ledger_store,
    payment_run_store,
)
from app.ports.outbound.mail import mail_store
from tests.conftest import TEST_CTX
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.payment_runs import InMemoryPaymentRunStore

EMAIL_AT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
FIRST_LOAD = datetime(2026, 9, 1, tzinfo=UTC)
CUSTOMER = {"tenant": "ecorp", "principal": "cust-1", "claims": {"roles": ["customer"]}}
STAFF = {"tenant": "ecorp", "principal": "maya", "claims": {"roles": ["staff"]}}


@pytest.fixture
async def world():
    mailbox, callbacks = InMemoryMailStore(), InMemoryCallbackStore()
    mailbox.seed("ecorp", "VB-1", category="vendor_bank_change", sender="billing@umbrella.example", received_at=EMAIL_AT)
    with (
        ledger_store.overriding(InMemoryLedgerStore.seeded("ecorp")),
        action_store.overriding(InMemoryActionStore()),
        callback_store.overriding(callbacks),
        mail_store.overriding(mailbox),
        payment_run_store.overriding(InMemoryPaymentRunStore()),
    ):
        await callbacks.import_contacts("ecorp", {"umbrella": [("phone", "5550100")]}, FIRST_LOAD)
        yield


def client(ctx):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: ctx
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_staff_read_the_open_holds_with_the_amount_as_an_exact_string_and_the_step_each_waits_at(world):
    await usecases.hold_payment("ecorp", "controller", "ERP-9", "bank_details_changed", "call-hold", "VB-1")

    async with client(TEST_CTX) as http:
        response = await http.get("/v1/finance/overview")

    body = response.json()
    assert response.status_code == 200
    [hold] = body["holds"]
    assert hold["invoice_id"] == "ERP-9" and hold["vendor"] == "umbrella" and hold["stage"] == "needs_call" and "Phone the vendor" in hold["next_step"]
    assert isinstance(hold["amount"], str) and Decimal(hold["amount"]) > 0, "money is a string in JSON, never a float"
    assert body["last_run"] is None, "no run was prepared: null, not an empty run"
    assert body["bank_check"] is not None and set(body["bank_check"]["counts"]) == {"outside", "redirected", "twice", "different", "unseen", "unplaced", "paid_twice"}


async def test_a_tenant_with_no_bank_lines_and_no_run_gets_nulls_and_no_holds_not_zeros(world):
    async with client({"tenant": "other", "principal": "maya", "claims": {}}) as http:
        body = (await http.get("/v1/finance/overview")).json()

    assert body["holds"] == [] and body["last_run"] is None and body["bank_check"] is None


async def test_another_tenants_hold_is_not_in_this_tenants_overview(world):
    await action_store.get().record_action("other", "controller", "hold_payment", "ERP-9", "bank_details_changed", Decimal("100.00"), "EUR", "hold_payment:ERP-9", "call-other", "mail:VB-1")

    async with client(TEST_CTX) as http:
        body = (await http.get("/v1/finance/overview")).json()

    assert body["holds"] == []


async def test_a_deployment_that_does_not_show_the_finance_domain_answers_not_found(world, monkeypatch):
    monkeypatch.setattr(settings, "enabled_domains", "ecorp")

    async with client(TEST_CTX) as http:
        response = await http.get("/v1/finance/overview")

    assert response.status_code == 404 and "not enabled" in response.json()["detail"]


async def test_a_customer_of_the_tenant_is_refused_and_a_person_with_a_staff_role_is_not(world, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "staff_roles", "staff")

    async with client(CUSTOMER) as http:
        refused = await http.get("/v1/finance/overview")
    async with client(STAFF) as http:
        allowed = await http.get("/v1/finance/overview")

    assert refused.status_code == 403 and allowed.status_code == 200
