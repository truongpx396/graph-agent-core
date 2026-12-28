"""The store's statements, hermetically: a fake connection records every statement and its parameters (constitution Principle I).

What it holds: every statement names the tenant and carries it; a person's reads name that person; a change to a connection names whose it
is; the upsert targets the account's unique key; choosing one clears the previous one on the same connection (so in the caller's one
transaction). That the SQL does what it says against a real Postgres is tests/integration/test_connected_apps_store.py's, in the host.
"""
import re
import uuid
from datetime import UTC, datetime

import pytest

from connected_apps import store

TENANT = "tenant-under-test"
PRINCIPAL = "lan"
NOW = datetime(2026, 12, 26, tzinfo=UTC)
ID = str(uuid.uuid4())


def _row(**overrides):
    values = {
        "id": uuid.UUID(ID), "tenant": TENANT, "app": "gmail", "scope": "personal", "owner": PRINCIPAL, "account": "sub-1",
        "display_name": "lan@example.com", "label": None, "granted": ["mail.read"], "status": "active", "in_use": True, "expires": None,
        "created_by": PRINCIPAL, "created_at": NOW, "updated_at": NOW, "last_used_at": None,
    }
    values.update(overrides)
    return tuple(values.values())


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return list(self._rows)


class FakeConnection:
    def __init__(self, *results):
        self.statements: list[tuple[str, tuple]] = []
        self.locks: list[str] = []
        self._results = list(results)

    async def execute(self, sql, params=()):
        if "pg_advisory_xact_lock" in sql:  # reads and changes no row, and answers nothing
            self.locks.append(params[0])
            return _Cursor([])
        self.statements.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._results.pop(0) if self._results else [])


# The columns each table has (sql/001-connections.sql), so an INSERT naming anything else fails here and not first against a real database.
_TABLE_COLUMNS = {
    "ca_connections": {
        "id", "tenant", "app", "scope", "owner", "provider_account_id", "display_name", "label", "granted_scopes", "status", "in_use", "sealed_secret",
        "secret_key_id", "sealed_access_token", "access_expires_at", "created_by", "created_at", "updated_at", "last_used_at",
    },
    "ca_connection_events": {"id", "tenant", "connection_id", "app", "scope", "owner", "actor", "kind", "at", "detail"},
}


def _assert_tenant_scoped(conn: FakeConnection) -> None:
    assert conn.statements, "nothing ran"
    for sql, params in conn.statements:
        insert = re.match(r"INSERT INTO (\w+) \(([\w, ]*)\) VALUES \(([^)]*)\)", sql)
        assert insert or not sql.startswith("INSERT"), f"an INSERT whose column list is not plain column names: {sql}"
        if insert:
            columns = [column.strip() for column in insert.group(2).split(",")]
            assert set(columns) <= _TABLE_COLUMNS[insert.group(1)], f"{insert.group(1)} has no column among {columns}"
            assert insert.group(3).count("%s") + insert.group(3).count("'") // 2 == len(columns), f"columns and values differ in: {sql}"
        names_tenant = re.search(r"\btenant = %s", sql) or re.search(r"INSERT INTO \w+ \(([^)]*\b)?tenant\b", sql)
        assert names_tenant, f"no tenant in: {sql}"
        assert TENANT in params, f"the tenant is not a parameter of: {sql}"


UPSERT = {
    "tenant": TENANT, "app": "gmail", "scope": "personal", "owner": PRINCIPAL, "provider_account_id": "sub-1", "display_name": "lan@example.com",
    "granted_scopes": ("mail.read",), "sealed_secret": b"sealed", "secret_key_id": "k1", "sealed_access_token": None, "access_expires_at": None,
    "created_by": PRINCIPAL,
}


async def test_upsert_targets_the_accounts_unique_key_and_reports_a_new_row():
    conn = FakeConnection([(*_row(), True)])

    connection, created = await store.upsert_connection(conn, **UPSERT)

    sql, params = conn.statements[0]
    assert "ON CONFLICT (tenant, app, scope, (COALESCE(owner, '')), provider_account_id) DO UPDATE" in sql
    assert created and connection.id == ID and connection.granted_scopes == ("mail.read",) and connection.name == "lan@example.com"
    assert b"sealed" in params and "sealed" not in repr(connection)
    _assert_tenant_scoped(conn)


async def test_upsert_keeps_the_rename_and_in_use_and_who_first_connected():
    conn = FakeConnection([(*_row(), False)])

    await store.upsert_connection(conn, **UPSERT)

    update = conn.statements[0][0].split("DO UPDATE SET", 1)[1]
    for kept in ("label", "in_use", "created_by", "created_at"):
        assert not re.search(rf"\b{kept} =", update), f"a reconnect must not overwrite {kept}"


@pytest.mark.parametrize(("scope", "owner"), [("personal", None), ("team", PRINCIPAL), ("personal", "")])
async def test_an_owner_that_does_not_match_the_scope_is_refused_before_any_sql(scope, owner):
    conn = FakeConnection()

    with pytest.raises(ValueError, match="owner"):
        await store.upsert_connection(conn, **{**UPSERT, "scope": scope, "owner": owner})

    assert conn.statements == []


async def test_a_persons_reads_name_that_person():
    conn = FakeConnection([_row()], [_row(), _row(scope="team", owner=None)])

    await store.get_for_owner(conn, tenant=TENANT, principal=PRINCIPAL, connection_id=ID)
    listed = await store.list_visible(conn, tenant=TENANT, principal=PRINCIPAL)

    for sql, params in conn.statements:
        assert "owner = %s OR scope = 'team'" in sql and PRINCIPAL in params
    assert [c.scope for c in listed] == ["personal", "team"]
    _assert_tenant_scoped(conn)


async def test_a_listing_never_reads_the_sealed_columns():
    conn = FakeConnection([])

    await store.list_visible(conn, tenant=TENANT, principal=PRINCIPAL)

    assert "sealed" not in conn.statements[0][0]


@pytest.mark.parametrize("owner", [PRINCIPAL, None])
async def test_choosing_clears_the_previous_one_on_the_same_connection_first(owner):
    conn = FakeConnection([], [(uuid.UUID(ID),)])

    assert await store.choose_in_use(conn, tenant=TENANT, owner=owner, connection_id=ID)

    (clear, clear_params), (choose, choose_params) = conn.statements
    assert "SET in_use = false" in clear and "SET in_use = true" in choose
    assert len(conn.locks) == 1 and TENANT in conn.locks[0], "two clicks at once would break the one-in-use index"
    expected_scope = "team" if owner is None else "personal"
    for sql, params in conn.statements:
        assert "owner IS NOT DISTINCT FROM %s::text" in sql and expected_scope in params
    _assert_tenant_scoped(conn)


@pytest.mark.parametrize(
    "call",
    [
        lambda conn: store.rename(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID, label="Work"),
        lambda conn: store.delete(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID),
        lambda conn: store.choose_in_use(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID),
    ],
)
async def test_a_change_names_whose_connection_it_is(call):
    conn = FakeConnection()

    await call(conn)

    for sql, params in conn.statements:
        assert "owner IS NOT DISTINCT FROM %s::text" in sql and PRINCIPAL in params
    _assert_tenant_scoped(conn)


@pytest.mark.parametrize(
    "call",
    [
        lambda conn: store.credentials(conn, tenant=TENANT, connection_id=ID),
        lambda conn: store.mark_needs_reconnect(conn, tenant=TENANT, connection_id=ID),
        lambda conn: store.replace_credentials(
            conn, tenant=TENANT, connection_id=ID, sealed_secret=b"s", secret_key_id="k", sealed_access_token=None, access_expires_at=None,
        ),
        lambda conn: store.touch(conn, tenant=TENANT, connection_id=ID),
        lambda conn: store.shares_account(conn, tenant=TENANT, connection_id=ID, provider_account_id="sub-1", apps=("gmail", "googlecalendar")),
        lambda conn: store.record_event(
            conn, tenant=TENANT, connection_id=ID, app="gmail", scope="personal", owner=PRINCIPAL, actor=PRINCIPAL, kind="connected",
        ),
    ],
)
async def test_every_other_statement_is_tenant_scoped(call):
    conn = FakeConnection()

    await call(conn)

    _assert_tenant_scoped(conn)


@pytest.mark.parametrize(
    "call",
    [
        lambda conn: store.get_for_owner(conn, tenant=TENANT, principal=PRINCIPAL, connection_id="not-a-uuid"),
        lambda conn: store.credentials(conn, tenant=TENANT, connection_id="1; DROP TABLE x"),
        lambda conn: store.choose_in_use(conn, tenant=TENANT, owner=None, connection_id=""),
        lambda conn: store.rename(conn, tenant=TENANT, owner=PRINCIPAL, connection_id="x", label="Work"),
        lambda conn: store.mark_needs_reconnect(conn, tenant=TENANT, connection_id="x"),
        lambda conn: store.delete(conn, tenant=TENANT, owner=PRINCIPAL, connection_id="x"),
    ],
)
async def test_an_id_that_is_not_a_uuid_is_a_missing_connection_not_a_database_error(call):
    conn = FakeConnection()

    assert not await call(conn)
    assert conn.statements == []


@pytest.mark.parametrize("label", ["", "   ", "x" * 61])
async def test_a_name_must_be_1_to_60_characters(label):
    with pytest.raises(ValueError, match="1 to 60"):
        await store.rename(FakeConnection(), tenant=TENANT, owner=PRINCIPAL, connection_id=ID, label=label)


async def test_a_rename_is_stored_trimmed():
    conn = FakeConnection([(uuid.UUID(ID),)])

    assert await store.rename(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID, label="  Work  ")

    assert conn.statements[0][1][0] == "Work"


async def test_a_name_loses_what_cannot_be_seen_and_none_goes_back_to_the_providers():
    conn = FakeConnection()

    await store.rename(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID, label="Wo\u202erk\u200b\n mail")
    await store.rename(conn, tenant=TENANT, owner=PRINCIPAL, connection_id=ID, label=None)

    assert [params[0] for _, params in conn.statements] == ["Work mail", None]


async def test_an_event_detail_is_bounded_and_an_unknown_kind_refused():
    conn = FakeConnection()

    await store.record_event(
        conn, tenant=TENANT, connection_id=None, app="gmail", scope="team", owner=None, actor="system", kind="refresh_refused", detail="e" * 500,
    )
    assert len(conn.statements[0][1][-1]) == store.DETAIL_MAX
    with pytest.raises(ValueError, match="unknown event kind"):
        await store.record_event(conn, tenant=TENANT, connection_id=None, app="gmail", scope="team", owner=None, actor="x", kind="hacked")
