"""A ticket number reaches only its requester's ticket (pattern 170), against a REAL Postgres (app/domains/support/store.py).

The fake-cursor tests pin the statement's text; this runs it, so the predicate is shown to stop a read, a comment and an escalation of another person's ticket in the same
tenant, and to leave all three to the team (`requester=None`). Self-skips (never fails) without Docker, like every `integration` test."""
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


async def test_a_ticket_number_reaches_only_its_requesters_ticket_unless_the_caller_is_the_team(tickets):
    tenant = f"t-{uuid.uuid4().hex}"
    mine = await tickets.create_ticket(tenant, "cust-1", "Cannot log in", "d", "normal")

    assert (await tickets.get_ticket(tenant, mine, requester="cust-1"))["subject"] == "Cannot log in"
    assert await tickets.get_ticket(tenant, mine, requester="cust-2") is None
    assert (await tickets.get_ticket(tenant, mine, requester=None))["id"] == mine


async def test_another_requesters_comment_is_refused_and_leaves_no_row(tickets):
    tenant = f"t-{uuid.uuid4().hex}"
    mine = await tickets.create_ticket(tenant, "cust-1", "Cannot log in", "d", "normal")

    assert await tickets.add_comment(tenant, mine, "not mine", requester="cust-2") is False
    assert (await tickets.get_ticket(tenant, mine, requester=None))["notes"] is None

    assert await tickets.add_comment(tenant, mine, "still broken", requester="cust-1") is True
    assert await tickets.add_comment(tenant, mine, "we are on it", requester=None) is True
    assert (await tickets.get_ticket(tenant, mine, requester=None))["notes"] == "still broken\nwe are on it"


async def test_another_requesters_escalation_changes_nothing(tickets):
    tenant = f"t-{uuid.uuid4().hex}"
    mine = await tickets.create_ticket(tenant, "cust-1", "Refund please", "d", "normal")

    assert await tickets.escalate_ticket(tenant, mine, "page everyone", requester="cust-2") is False
    after = await tickets.get_ticket(tenant, mine, requester=None)
    assert after["status"] == "open" and after["escalation_reason"] is None

    assert await tickets.escalate_ticket(tenant, mine, "needs a refund", requester="cust-1") is True
    assert (await tickets.get_ticket(tenant, mine, requester=None))["status"] == "escalated"


async def test_the_team_still_stops_at_its_own_tenant(tickets):
    tenant, other = f"t-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    theirs = await tickets.create_ticket(other, "cust-9", "Someone else's", "d", "normal")

    assert await tickets.get_ticket(tenant, theirs, requester=None) is None
    assert await tickets.add_comment(tenant, theirs, "x", requester=None) is False
    assert await tickets.escalate_ticket(tenant, theirs, "x", requester=None) is False
