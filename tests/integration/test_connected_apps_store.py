"""The connected apps store's statements against a REAL Postgres (postgres-init/50-connected-apps.sql; specs/038): what
packages/connections/tests/test_store.py's fake connection can only echo.

The script applies twice; the upsert's ON CONFLICT finds the account's unique index (an expression index Postgres must infer); one connection
in use per person per app and per team per app; two tenants and two people never see each other's rows; the CHECKs refuse a personal row
with no owner and a label too long; a refused refresh's mark commits; the refresh lock holds a second transaction; the flow store's GETDEL against
a real Redis. Self-skips without Docker, like every `integration` test."""
import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
import redis.asyncio as redis
from cryptography.fernet import Fernet
from psycopg import errors as pg_errors

import connected_apps
from connected_apps import host, migrate, store, tokens
from connected_apps.settings import ConnectedAppsSettings
from connected_apps.vault import Vault
from tests.connections.memory_world import MAIL
from tests.containers import ensure_postgres, ensure_redis
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration

SCRIPT = "50-connected-apps.sql"


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop


@pytest.fixture
async def connection(appdata_url):
    await reapply(appdata_url, SCRIPT)  # the cached container may predate it

    @asynccontextmanager
    async def open_one():
        # NOT autocommit: like the app's pool, one block is one transaction.
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    return open_one


def tenant() -> str:
    return f"ca-{uuid.uuid4().hex}"


async def connect(conn, t, *, owner="lan", account="sub-1", app="gmail", name="lan@example.com"):
    return await store.upsert_connection(
        conn, tenant=t, app=app, scope="personal" if owner else "team", owner=owner, provider_account_id=account, display_name=name,
        granted_scopes=("mail.read",), sealed_secret=b"sealed", secret_key_id="k1", sealed_access_token=None, access_expires_at=None,
        created_by=owner or "admin",
    )


async def test_the_script_applies_twice(appdata_url):
    await reapply(appdata_url, SCRIPT)
    await reapply(appdata_url, SCRIPT)


async def test_the_packages_own_migrate_applies_the_schema_through_a_driver_twice(appdata_url):
    for _ in range(2):  # what another host runs; the `connect` meta-command is psql's, and a driver must not be sent it
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            await conn.execute("SET LOCAL lock_timeout = '5s'")
            assert await migrate.apply(conn) == ["001-connections.sql"]


async def test_the_same_account_connected_again_is_one_row_that_keeps_its_name_and_in_use(connection):
    t = tenant()
    async with connection() as conn:
        first, created = await connect(conn, t)
        await store.rename(conn, tenant=t, owner="lan", connection_id=first.id, label="Work")
        await store.choose_in_use(conn, tenant=t, owner="lan", connection_id=first.id)
        await store.mark_needs_reconnect(conn, tenant=t, connection_id=first.id)
    async with connection() as conn:
        again, created_again = await connect(conn, t, name="Lan Nguyen")

    assert created and not created_again
    assert again.id == first.id and again.label == "Work" and again.in_use and again.status == "active" and again.display_name == "Lan Nguyen"


async def test_the_team_and_a_person_connecting_the_same_account_are_two_rows(connection):
    t = tenant()
    async with connection() as conn:
        mine, _ = await connect(conn, t, owner="lan")
        team, created = await connect(conn, t, owner=None)

    assert created and mine.id != team.id and team.scope == "team" and team.owner is None


async def test_choosing_one_clears_the_other_and_the_index_refuses_two_in_use(connection):
    t = tenant()
    async with connection() as conn:
        a, _ = await connect(conn, t, account="sub-a")
        b, _ = await connect(conn, t, account="sub-b")
        assert await store.choose_in_use(conn, tenant=t, owner="lan", connection_id=a.id)
        assert await store.choose_in_use(conn, tenant=t, owner="lan", connection_id=b.id)
        listed = {c.provider_account_id: c.in_use for c in await store.list_visible(conn, tenant=t, principal="lan")}

    assert listed == {"sub-a": False, "sub-b": True}
    with pytest.raises(pg_errors.UniqueViolation):
        async with connection() as conn:
            await conn.execute("UPDATE ca_connections SET in_use = true WHERE tenant = %s", (t,))


async def test_two_tenants_and_two_people_never_see_each_others_connections(connection):
    t1, t2 = tenant(), tenant()
    async with connection() as conn:
        lans, _ = await connect(conn, t1, owner="lan")
        await connect(conn, t1, owner="minh", account="sub-m")
        team, _ = await connect(conn, t1, owner=None, account="sub-t")
        await connect(conn, t2, owner="lan")

        seen_by_lan = {c.id for c in await store.list_visible(conn, tenant=t1, principal="lan")}
        assert seen_by_lan == {lans.id, team.id}
        assert await store.get_for_owner(conn, tenant=t1, principal="minh", connection_id=lans.id) is None
        assert await store.get_for_owner(conn, tenant=t2, principal="lan", connection_id=lans.id) is None
        assert await store.credentials(conn, tenant=t2, connection_id=lans.id) is None
        assert not await store.rename(conn, tenant=t1, owner="minh", connection_id=lans.id, label="Mine now")
        assert not await store.rename(conn, tenant=t1, owner=None, connection_id=lans.id, label="Team now")
        assert await store.delete(conn, tenant=t1, owner="minh", connection_id=lans.id) is None
        assert (await store.credentials(conn, tenant=t1, connection_id=lans.id)).sealed_secret == b"sealed"


async def test_a_shared_sign_in_is_seen_across_apps_and_people_but_not_tenants(connection):
    t, elsewhere = tenant(), tenant()
    google = ("gmail", "googlecalendar")
    async with connection() as conn:
        mail, _ = await connect(conn, t)
        await connect(conn, elsewhere, app="googlecalendar")
        await connect(conn, t, app="notion")
        assert not await store.shares_account(conn, tenant=t, connection_id=mail.id, provider_account_id="sub-1", apps=google)
        await connect(conn, t, owner="minh", app="googlecalendar")
        assert await store.shares_account(conn, tenant=t, connection_id=mail.id, provider_account_id="sub-1", apps=google)


async def test_two_pages_of_one_person_are_one_sign_in(connection):
    """Facebook withdraws a person's whole grant, so a Page still in use would stop when another is disconnected."""
    t = tenant()
    async with connection() as conn:
        shop, _ = await connect(conn, t, app="facebook", account="77/10")
        await connect(conn, t, owner="minh", app="facebook", account="78/10")
        assert not await store.shares_account(conn, tenant=t, connection_id=shop.id, provider_account_id="77/10", apps=("facebook",))
        await connect(conn, t, owner="minh", app="facebook", account="77/11")
        assert await store.shares_account(conn, tenant=t, connection_id=shop.id, provider_account_id="77/10", apps=("facebook",))


async def test_two_choices_at_once_leave_one_in_use(connection):
    t = tenant()
    async with connection() as conn:
        made = [(await connect(conn, t, account=f"sub-{n}"))[0].id for n in range(4)]

    async def choose(connection_id):
        async with connection() as conn:
            return await store.choose_in_use(conn, tenant=t, owner="lan", connection_id=connection_id)

    assert all(await asyncio.gather(*(choose(connection_id) for connection_id in made)))
    async with connection() as conn:
        assert sum(c.in_use for c in await store.list_visible(conn, tenant=t, principal="lan")) == 1


async def test_a_deleted_connection_leaves_its_events(connection):
    t = tenant()
    async with connection() as conn:
        made, _ = await connect(conn, t)
        await store.record_event(conn, tenant=t, connection_id=made.id, app="gmail", scope="personal", owner="lan", actor="lan", kind="connected")
        gone = await store.delete(conn, tenant=t, owner="lan", connection_id=made.id)
        await store.record_event(conn, tenant=t, connection_id=made.id, app="gmail", scope="personal", owner="lan", actor="lan", kind="disconnected")
        cur = await conn.execute("SELECT kind FROM ca_connection_events WHERE tenant = %s ORDER BY id", (t,))
        kinds = [row[0] for row in await cur.fetchall()]

    assert gone is not None and gone.id == made.id
    assert kinds == ["connected", "disconnected"]


INSERT = "INSERT INTO ca_connections (id, tenant, app, scope, owner, provider_account_id, display_name, label, sealed_secret, secret_key_id, created_by) "


@pytest.mark.parametrize(
    "statement",
    [
        INSERT + "VALUES (gen_random_uuid(), %s, 'gmail', 'personal', NULL, 'a', 'n', NULL, 'x', 'k', 'x')",
        INSERT + "VALUES (gen_random_uuid(), %s, 'gmail', 'team', 'lan', 'a', 'n', NULL, 'x', 'k', 'x')",
        INSERT + "VALUES (gen_random_uuid(), %s, 'gmail', 'personal', 'lan', 'a', 'n', repeat('x', 61), 'x', 'k', 'x')",
        "INSERT INTO ca_connection_events (tenant, app, scope, actor, kind) VALUES (%s, 'gmail', 'team', 'x', 'hacked')",
    ],
)
async def test_the_checks_refuse_what_the_store_never_writes(connection, statement):
    with pytest.raises(pg_errors.CheckViolation):
        async with connection() as conn:
            await conn.execute(statement, (tenant(),))


async def test_the_flow_store_takes_a_flow_once_against_a_real_redis(monkeypatch):
    from app import connections_integration

    client = redis.Redis.from_url(ensure_redis()["redis_url"], decode_responses=True)
    monkeypatch.setattr(connections_integration.redis_client, "get_client", lambda: client)
    flows = connections_integration.RedisFlowStore()
    state = uuid.uuid4().hex
    try:
        await flows.put(state, "flow", 60)
        assert 0 < await client.ttl("ca:flow:" + state) <= 60
        assert await flows.take(state) == "flow"
        assert await flows.take(state) is None
    finally:
        await client.aclose()


async def test_a_refused_refresh_leaves_the_account_marked_and_the_event_written(connection, monkeypatch):
    # The mark is written on the refresh's own transaction: raising out of that block would roll it back and the next call would spend the
    # refused refresh token again.
    keys = Fernet.generate_key().decode()
    settings = ConnectedAppsSettings(_env_file=None, connected_apps_enabled="mail", connected_apps_keys=keys,
                                     connected_apps_public_url="https://api.example.com", google_oauth_client_id="id", google_oauth_client_secret="s")

    class Source:
        def connection(self):
            return connection()

    monkeypatch.setattr(host, "_host", None)
    connected_apps.configure(source=Source(), flows=None, settings=settings,  # type: ignore[arg-type]  # a refresh never takes a flow
                             transport=httpx.MockTransport(lambda request: httpx.Response(400, json={"error": "invalid_grant"})))
    vault, t = Vault.from_settings(settings), tenant()
    sealed, key_id = vault.seal("refresh-token")
    async with connection() as conn:
        created, _ = await store.upsert_connection(
            conn, tenant=t, app="mail", scope="personal", owner="lan", provider_account_id="sub-1", display_name="lan@example.com",
            granted_scopes=("mail.read",), sealed_secret=sealed, secret_key_id=key_id, sealed_access_token=vault.seal("old")[0],
            access_expires_at=datetime.now(UTC) - timedelta(minutes=1), created_by="lan",
        )

    with pytest.raises(tokens.NeedsReconnectError):
        await tokens.credential(t, created, MAIL)

    async with connection() as conn:
        (status,) = await (await conn.execute("SELECT status FROM ca_connections WHERE tenant = %s", (t,))).fetchone()
        kinds = [row[0] for row in await (await conn.execute("SELECT kind FROM ca_connection_events WHERE tenant = %s", (t,))).fetchall()]
    assert status == "needs_reconnect" and kinds == ["refresh_refused"]


async def test_the_refresh_lock_holds_a_second_transaction_until_the_first_ends(connection):
    t, connection_id = tenant(), str(uuid.uuid4())
    async with connection() as first:
        await store.lock_connection(first, tenant=t, connection_id=connection_id)
        with pytest.raises(pg_errors.LockNotAvailable):
            async with connection() as second:
                await second.execute("SET LOCAL lock_timeout = '200ms'")
                await store.lock_connection(second, tenant=t, connection_id=connection_id)
        async with connection() as other:  # another connection's key is not held
            await other.execute("SET LOCAL lock_timeout = '200ms'")
            await store.lock_connection(other, tenant=t, connection_id=str(uuid.uuid4()))
    async with connection() as after:  # released with the first transaction
        await after.execute("SET LOCAL lock_timeout = '200ms'")
        await asyncio.wait_for(store.lock_connection(after, tenant=t, connection_id=connection_id), 5)
