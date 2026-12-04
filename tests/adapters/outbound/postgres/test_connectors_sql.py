"""The statements `PgConnectorStore` runs (specs/029). Fake cursors, so this proves statement SHAPE: that every one names the tenant in its WHERE and passes it as a parameter,
and that only the two reads meant to carry the credential select it. It does not prove what a real Postgres does with them."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from app.adapters.outbound.postgres import connectors as pg


class _Cursor:
    def __init__(self, rows, rowcount=1):
        self._rows = rows
        self.rowcount = rowcount

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self, rows, rowcount=1):
        self.calls = []
        self._rows, self._rowcount = rows, rowcount

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._rows, self._rowcount)


@pytest.fixture
def connection(monkeypatch):
    holder = {}

    def use(rows=(), rowcount=1):
        holder["c"] = _Connection(list(rows), rowcount)
        return holder["c"]

    @asynccontextmanager
    async def get_connection():
        yield holder["c"]

    monkeypatch.setattr(pg, "get_connection", get_connection)
    return use


ROW = ("c1", "slack", "#ops", "a1b2", ["ops"], True, "alice", datetime(2026, 12, 5, tzinfo=UTC))


async def test_a_list_names_the_tenant_and_selects_only_the_last_four_characters_of_the_secret(connection):
    conn = connection([ROW])

    listed = await pg.PgConnectorStore().for_tenant("acme")

    sql, params = conn.calls[0]
    assert "WHERE tenant = %s" in sql and params == ("acme",)
    assert "right(secret, 4)" in sql and " secret," not in sql.replace("right(secret, 4)", "")
    assert listed[0].secret_hint == "a1b2" and listed[0].domains == ("ops",)


async def test_every_write_is_scoped_to_the_tenant_and_the_connector(connection):
    conn = connection([ROW])
    store = pg.PgConnectorStore()

    await store.create(tenant="acme", connector_id="c1", kind="slack", name="#ops", secret="https://hooks.slack.com/services/T/B/x", domains=["ops"], enabled=True, principal="alice")
    await store.update(tenant="acme", connector_id="c1", name="#ops", secret=None, domains=[], enabled=False, principal="bob")
    await store.delete("acme", "c1")

    create, update, delete = (call for call in conn.calls)
    assert create[1][0] == "acme"
    assert "WHERE tenant = %s AND id = %s" in update[0] and update[1][-2:] == ("acme", "c1")
    assert "secret = COALESCE(%s, secret)" in update[0] and update[1][1] is None, "no new URL keeps the stored one"
    assert "WHERE tenant = %s AND id = %s" in delete[0] and delete[1] == ("acme", "c1")


async def test_an_update_of_another_tenants_connector_finds_nothing(connection):
    connection([])

    assert await pg.PgConnectorStore().update(tenant="other", connector_id="c1", name="x", secret=None, domains=[], enabled=True, principal="mallory") is None


async def test_delete_says_whether_a_row_went(connection):
    connection(rowcount=0)

    assert await pg.PgConnectorStore().delete("acme", "nope") is False


async def test_delivery_picks_enabled_connectors_that_name_the_domain_or_none(connection):
    conn = connection([("c1", "slack", "#ops", "https://hooks.slack.com/services/T/B/x")])

    targets = await pg.PgConnectorStore().for_delivery("acme", "ops")

    sql, params = conn.calls[0]
    assert "tenant = %s AND enabled" in sql and "cardinality(domains) = 0 OR %s = ANY(domains)" in sql
    assert params == ("acme", "ops")
    assert targets[0].secret.startswith("https://hooks.slack.com/")


async def test_the_secret_read_for_a_test_message_is_tenant_scoped_too(connection):
    conn = connection([("c1", "slack", "#ops", "https://hooks.slack.com/services/T/B/x")])

    await pg.PgConnectorStore().secret("acme", "c1")

    assert "WHERE tenant = %s AND id = %s" in conn.calls[0][0] and conn.calls[0][1] == ("acme", "c1")
