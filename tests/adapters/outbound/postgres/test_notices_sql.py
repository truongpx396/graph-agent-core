"""The statements `PgNoticeStore` runs (specs/034, Part 4). Fake cursors, so this proves statement SHAPE: the tenant is in every WHERE and passed as a parameter, the cleanup
rides on the write, and a caller with no domain reads nothing. It does not prove what a real Postgres does with them."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from app.adapters.outbound.postgres import notices as pg
from app.ports.outbound.notices import KEEP_DAYS, Notice


class _Column:
    def __init__(self, name):
        self.name = name


class _Cursor:
    def __init__(self, rows):
        self._rows = rows
        self.description = [_Column(c) for c in ("id", "domain", "channel", "severity", "text", "thread_id", "created_at")]

    async def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self, rows=()):
        self.calls = []
        self._rows = list(rows)

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._rows)

    @asynccontextmanager
    async def transaction(self):
        self.calls.append(("BEGIN", ()))
        yield
        self.calls.append(("COMMIT", ()))


@pytest.fixture
def connection(monkeypatch):
    holder = {}

    def use(rows=()):
        holder["c"] = _Connection(rows)
        return holder["c"]

    @asynccontextmanager
    async def get_connection():
        yield holder["c"]

    monkeypatch.setattr(pg, "get_connection", get_connection)
    return use


async def test_a_notice_is_written_and_the_tenants_old_ones_forgotten_in_one_transaction(connection):
    conn = connection()

    await pg.PgNoticeStore().record("acme", "support", "support-runs", "critical", "run waiting", "sysrun:abc")

    begin, (insert, insert_params), (delete, delete_params), commit = conn.calls
    assert (begin[0], commit[0]) == ("BEGIN", "COMMIT")
    assert insert.startswith("INSERT INTO team_notices") and insert_params == ("acme", "support", "support-runs", "critical", "run waiting", "sysrun:abc")
    assert delete.startswith("DELETE FROM team_notices WHERE tenant = %s") and delete_params == ("acme", KEEP_DAYS), "only this tenant's old rows"


async def test_the_list_is_the_tenants_of_these_domains_and_of_none_critical_first(connection):
    when = datetime(2026, 12, 8, tzinfo=UTC)
    conn = connection([(7, None, "mailbox-alerts", "critical", "suspected attack", None, when)])

    found = await pg.PgNoticeStore().list_for("acme", ["support", "ops"], 50)

    [(sql, params)] = conn.calls
    assert "WHERE tenant = %s AND (domain = ANY(%s) OR domain IS NULL)" in sql
    assert "ORDER BY (severity = 'critical') DESC, created_at DESC LIMIT %s" in sql
    assert params == ("acme", ["support", "ops"], 50)
    assert found == [Notice(7, None, "mailbox-alerts", "critical", "suspected attack", None, when)]


async def test_a_caller_with_no_domain_reads_nothing_and_the_database_is_not_asked(connection):
    conn = connection()

    assert await pg.PgNoticeStore().list_for("acme", [], 50) == []
    assert conn.calls == []
