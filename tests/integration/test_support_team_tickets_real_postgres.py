"""`list_team_tickets` against a REAL Postgres (app/domains/support/store.py): the lookup a mail run uses to see that a problem is already tracked.

The fake-cursor test pins the statement; this runs it, and runs the defect it replaces: a ticket's requester is whoever's identity wrote the row, so a lookup by requester (the runner's)
cannot see the ticket an approver's answer wrote. Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest

from app.domains.support import store as support_store
from tests.containers import ensure_postgres

pytestmark = pytest.mark.integration


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]


@pytest.fixture
def tickets(monkeypatch, appdata_url):
    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    monkeypatch.setattr(support_store, "get_connection", get_connection)
    return support_store


async def test_the_team_sees_every_requesters_tickets_newest_first_and_only_its_own_tenants(tickets):
    tenant, other = f"t-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    first = await tickets.create_ticket(tenant, "maya", "Checkout declines cards", "d", "high")
    second = await tickets.create_ticket(tenant, "tom", "Cannot reset password", "d", "normal")
    await tickets.create_ticket(other, "maya", "Someone else's ticket", "d", "normal")

    team = await tickets.list_team_tickets(tenant)

    assert [t["id"] for t in team] == [second, first]
    assert {t["subject"] for t in team} == {"Checkout declines cards", "Cannot reset password"}


async def test_a_lookup_by_requester_cannot_see_a_ticket_an_approvers_answer_wrote(tickets):
    tenant = f"t-{uuid.uuid4().hex}"
    await tickets.create_ticket(tenant, "maya", "Checkout declines cards", "d", "high")  # written under the approver's name

    assert await tickets.list_tickets_for_requester(tenant, "mail-runner") == []  # what the playbook's old lookup saw
    assert len(await tickets.list_team_tickets(tenant)) == 1


async def test_the_list_is_bounded(tickets):
    tenant = f"t-{uuid.uuid4().hex}"
    for n in range(4):
        await tickets.create_ticket(tenant, "maya", f"Problem {n}", "d", "normal")

    assert len(await tickets.list_team_tickets(tenant, limit=3)) == 3
