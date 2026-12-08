"""Incidents per tenant against a REAL Postgres (app/domains/ops/store.py, postgres-init/34-ops-incidents-tenant.sql, docs/ACCESS_PATTERNS.md 155).

The fake-cursor tests pin the statements; this runs them, and runs the leak they close: the mail incident playbook writes a tenant's customer-mail references into an
incident, and the list read every row, so another tenant's ops people saw it. Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest

from app.domains.ops import store as ops_store
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop


@pytest.fixture
async def incidents(monkeypatch, appdata_url):
    await reapply(appdata_url, "34-ops-incidents-tenant.sql")  # the cached container may predate it; twice is safe

    @asynccontextmanager
    async def get_connection():
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    monkeypatch.setattr(ops_store, "get_connection", get_connection)
    return ops_store


async def test_a_tenant_lists_only_its_own_incidents(incidents):
    tenant, other = f"t-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    mine = await incidents.log_incident(tenant, "maya", "Checkout failing since 9am", "references: m-1")
    await incidents.log_incident(other, "sam", "Another tenant's customer mail", "references: m-2")

    listed = await incidents.list_recent_incidents(tenant)

    assert [i["id"] for i in listed] == [mine]
    assert all("Another tenant" not in i["summary"] for i in listed)


async def test_another_tenants_incident_number_resolves_nothing(incidents):
    tenant, other = f"t-{uuid.uuid4().hex}", f"t-{uuid.uuid4().hex}"
    theirs = await incidents.log_incident(other, "sam", "Their incident", None)

    assert await incidents.resolve_incident(tenant, theirs, "closing someone else's") is False
    assert (await incidents.list_recent_incidents(other, status="open"))[0]["id"] == theirs, "still open for its own tenant"


async def test_a_row_written_before_the_script_is_shown_to_no_tenant(incidents, appdata_url):
    async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
        cur = await conn.execute("INSERT INTO ops_incidents (opened_by, summary) VALUES ('legacy', %s) RETURNING id", [f"legacy {uuid.uuid4().hex}"])
        row = await cur.fetchone()
        assert row is not None
        legacy_id = row[0]

    for tenant in ("ecorp", f"t-{uuid.uuid4().hex}"):
        assert legacy_id not in {i["id"] for i in await incidents.list_recent_incidents(tenant, limit=1000)}


async def test_a_repeated_tool_call_id_returns_the_first_row_and_writes_no_second(incidents):
    tenant = f"t-{uuid.uuid4().hex}"
    call = f"call-{uuid.uuid4().hex}"

    first = await incidents.log_incident(tenant, "maya", "Checkout failing", None, tool_call_id=call)
    again = await incidents.log_incident(tenant, "maya", "Checkout failing", None, tool_call_id=call)

    assert again == first
    assert len(await incidents.list_recent_incidents(tenant)) == 1
