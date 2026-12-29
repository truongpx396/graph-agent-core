"""The only SQL the package runs, over `sql/001-connections.sql` (specs/038 data-model.md, "Stored: Postgres").

Every function takes the connection it runs on: the caller opens it (`connected_apps.host.connection()`), and one `async with` is one
transaction, so a change and its audit event commit together. The SQL is fixed text with `%s` parameters, and:

* every statement filters on, or inserts, the tenant (constitution Principle I);
* every read a person makes names that person, so a personal connection is seen only by its owner, and the team's by every member;
* every change to a connection names whose it is (`owner`, None for the team's), so a person's call can only ever touch their own row or,
  when the caller allowed it, the team's. Who may change the team's is the caller's decision (`Identity.can_manage_team`), not this module's.

A `Connection` never carries the sealed credential; `credentials()` reads it separately, for the one caller that opens it.

`owner IS NOT DISTINCT FROM %s` is the comparison that treats the team's NULL owner as a value: `owner = NULL` matches nothing.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import psycopg

Scope = Literal["personal", "team"]
Status = Literal["active", "needs_reconnect"]
EventKind = Literal["connected", "reconnected", "renamed", "chosen", "disconnected", "revoke_failed", "refresh_refused"]

EVENT_KINDS: frozenset[str] = frozenset({"connected", "reconnected", "renamed", "chosen", "disconnected", "revoke_failed", "refresh_refused"})
LABEL_MAX = 60
DISPLAY_NAME_MAX = 200
DETAIL_MAX = 200

# The columns a Connection is read from, in its field order. Never the sealed ones.
_COLUMNS = (
    "id, tenant, app, scope, owner, provider_account_id, display_name, label, granted_scopes, status, in_use, access_expires_at, "
    "created_by, created_at, updated_at, last_used_at"
)


@dataclass(frozen=True)
class Connection:
    id: str
    tenant: str
    app: str
    scope: Scope
    owner: str | None
    provider_account_id: str
    display_name: str
    label: str | None
    granted_scopes: tuple[str, ...]
    status: Status
    in_use: bool
    access_expires_at: datetime | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None

    @property
    def name(self) -> str:
        """What a person sees: their rename, else the provider's name for the account."""
        return self.label or self.display_name

    @property
    def full_name(self) -> str:
        """The name a person decides by: a rename beside the account it is, since "Work" does not say whose mailbox an email leaves from."""
        return f"{self.label} ({self.display_name})" if self.label and self.label != self.display_name else self.display_name


@dataclass(frozen=True)
class Credentials:
    sealed_secret: bytes
    secret_key_id: str
    sealed_access_token: bytes | None
    access_expires_at: datetime | None


def _connection(row: tuple[Any, ...]) -> Connection:
    (id_, tenant, app, scope, owner, account, display_name, label, granted, status, in_use, expires, created_by, created_at, updated_at,
     last_used_at) = row
    return Connection(
        id=str(id_), tenant=tenant, app=app, scope=scope, owner=owner, provider_account_id=account, display_name=display_name, label=label,
        granted_scopes=tuple(granted or ()), status=status, in_use=in_use, access_expires_at=expires, created_by=created_by,
        created_at=created_at, updated_at=updated_at, last_used_at=last_used_at,
    )


def _uuid(connection_id: str) -> uuid.UUID | None:
    """An id from a URL or a tool's state. One that is not a UUID is a connection that does not exist, not a database error."""
    try:
        return uuid.UUID(connection_id)
    except (ValueError, TypeError, AttributeError):
        return None


def _scope_of(owner: str | None) -> Scope:
    return "team" if owner is None else "personal"


def _check_owner(scope: Scope, owner: str | None) -> None:
    if (scope == "personal") != (owner is not None) or owner == "":
        raise ValueError("a personal connection has an owner and a team connection has none")


async def upsert_connection(
    conn: psycopg.AsyncConnection[Any],
    *,
    tenant: str,
    app: str,
    scope: Scope,
    owner: str | None,
    provider_account_id: str,
    display_name: str,
    granted_scopes: tuple[str, ...],
    sealed_secret: bytes,
    secret_key_id: str,
    sealed_access_token: bytes | None,
    access_expires_at: datetime | None,
    created_by: str,
) -> tuple[Connection, bool]:
    """Insert the connection, or (the same account connected again) give its row the new credentials and mark it active. The person's rename,
    whether it is in use and who first connected it are kept. Returns the row and whether it is new."""
    _check_owner(scope, owner)
    cur = await conn.execute(
        "INSERT INTO ca_connections (id, tenant, app, scope, owner, provider_account_id, display_name, granted_scopes, status, sealed_secret, "
        "secret_key_id, sealed_access_token, access_expires_at, created_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s, %s) "
        "ON CONFLICT (tenant, app, scope, (COALESCE(owner, '')), provider_account_id) DO UPDATE SET "
        "display_name = EXCLUDED.display_name, granted_scopes = EXCLUDED.granted_scopes, status = 'active', "
        "sealed_secret = EXCLUDED.sealed_secret, secret_key_id = EXCLUDED.secret_key_id, sealed_access_token = EXCLUDED.sealed_access_token, "
        "access_expires_at = EXCLUDED.access_expires_at, updated_at = now() "
        f"RETURNING {_COLUMNS}, (xmax = 0) AS created",
        (
            uuid.uuid4(), tenant, app, scope, owner, provider_account_id, display_name[:DISPLAY_NAME_MAX], list(granted_scopes), sealed_secret,
            secret_key_id, sealed_access_token, access_expires_at, created_by,
        ),
    )
    row = await cur.fetchone()
    if row is None:  # INSERT ... ON CONFLICT DO UPDATE ... RETURNING always returns the row
        raise RuntimeError("upsert_connection returned no row")
    return _connection(row[:-1]), bool(row[-1])


async def get_for_owner(conn: psycopg.AsyncConnection[Any], *, tenant: str, principal: str, connection_id: str) -> Connection | None:
    """The connection, if this person may see it: their own, or the team's. Another person's personal connection is None, as a missing one is."""
    key = _uuid(connection_id)
    if key is None:
        return None
    cur = await conn.execute(
        f"SELECT {_COLUMNS} FROM ca_connections WHERE tenant = %s AND id = %s AND (owner = %s OR scope = 'team')",
        (tenant, key, principal),
    )
    row = await cur.fetchone()
    return _connection(row) if row else None


async def list_visible(conn: psycopg.AsyncConnection[Any], *, tenant: str, principal: str) -> list[Connection]:
    """Every connection this person sees: their own, then the team's, each app's in the order they were connected."""
    cur = await conn.execute(
        f"SELECT {_COLUMNS} FROM ca_connections WHERE tenant = %s AND (owner = %s OR scope = 'team') "
        "ORDER BY app, scope, created_at, id",
        (tenant, principal),
    )
    return [_connection(row) for row in await cur.fetchall()]


async def credentials(conn: psycopg.AsyncConnection[Any], *, tenant: str, connection_id: str) -> Credentials | None:
    """The sealed credential of a connection the caller has already resolved for this person (account resolution, a refresh)."""
    key = _uuid(connection_id)
    if key is None:
        return None
    cur = await conn.execute(
        "SELECT sealed_secret, secret_key_id, sealed_access_token, access_expires_at FROM ca_connections WHERE tenant = %s AND id = %s",
        (tenant, key),
    )
    row = await cur.fetchone()
    return Credentials(bytes(row[0]), row[1], bytes(row[2]) if row[2] is not None else None, row[3]) if row else None


async def choose_in_use(conn: psycopg.AsyncConnection[Any], *, tenant: str, owner: str | None, connection_id: str) -> bool:
    """Make this the connection calls use for its app, and clear whichever was before, on the caller's one transaction (the partial unique
    index would refuse two). False when there is no such connection of this owner's."""
    key = _uuid(connection_id)
    if key is None:
        return False
    scope = _scope_of(owner)
    # Two clicks at once would each clear the old one and then both set theirs, which the index refuses as an error: the second waits instead.
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"connected_apps:in_use:{tenant}:{scope}:{owner or ''}",))
    await conn.execute(
        "UPDATE ca_connections SET in_use = false, updated_at = now() "
        "WHERE tenant = %s AND scope = %s AND owner IS NOT DISTINCT FROM %s::text AND in_use AND id <> %s "
        "AND app = (SELECT app FROM ca_connections WHERE tenant = %s AND id = %s AND scope = %s AND owner IS NOT DISTINCT FROM %s::text)",
        (tenant, scope, owner, key, tenant, key, scope, owner),
    )
    cur = await conn.execute(
        "UPDATE ca_connections SET in_use = true, updated_at = now() "
        "WHERE tenant = %s AND id = %s AND scope = %s AND owner IS NOT DISTINCT FROM %s::text RETURNING id",
        (tenant, key, scope, owner),
    )
    return await cur.fetchone() is not None


def clean_label(label: str) -> str:
    """The name is shown where a person decides (the approval card), so what cannot be seen is dropped: a character that turns the text around
    could make one account read as another."""
    label = "".join(ch for ch in " ".join(label.split()) if ch.isprintable()).strip()
    if not 1 <= len(label) <= LABEL_MAX:
        raise ValueError(f"a name is 1 to {LABEL_MAX} characters")
    return label


async def rename(conn: psycopg.AsyncConnection[Any], *, tenant: str, owner: str | None, connection_id: str, label: str | None) -> bool:
    """The person's own name for the account, or None for the provider's again."""
    label = clean_label(label) if label is not None else None
    key = _uuid(connection_id)
    if key is None:
        return False
    cur = await conn.execute(
        "UPDATE ca_connections SET label = %s, updated_at = now() "
        "WHERE tenant = %s AND id = %s AND scope = %s AND owner IS NOT DISTINCT FROM %s::text RETURNING id",
        (label, tenant, key, _scope_of(owner), owner),
    )
    return await cur.fetchone() is not None


async def mark_needs_reconnect(conn: psycopg.AsyncConnection[Any], *, tenant: str, connection_id: str) -> bool:
    """The provider refused a refresh, or no key opens the credential: the person must connect it again. It stays in use, so a call says so
    instead of quietly falling back to another account."""
    key = _uuid(connection_id)
    if key is None:
        return False
    cur = await conn.execute(
        "UPDATE ca_connections SET status = 'needs_reconnect', updated_at = now() WHERE tenant = %s AND id = %s RETURNING id",
        (tenant, key),
    )
    return await cur.fetchone() is not None


async def replace_credentials(
    conn: psycopg.AsyncConnection[Any],
    *,
    tenant: str,
    connection_id: str,
    sealed_secret: bytes,
    secret_key_id: str,
    sealed_access_token: bytes | None,
    access_expires_at: datetime | None,
) -> bool:
    """A refresh, or a reseal under the newest key: new credentials on the same row, which is active again."""
    key = _uuid(connection_id)
    if key is None:
        return False
    cur = await conn.execute(
        "UPDATE ca_connections SET sealed_secret = %s, secret_key_id = %s, sealed_access_token = %s, access_expires_at = %s, "
        "status = 'active', updated_at = now() WHERE tenant = %s AND id = %s RETURNING id",
        (sealed_secret, secret_key_id, sealed_access_token, access_expires_at, tenant, key),
    )
    return await cur.fetchone() is not None


async def lock_connection(conn: psycopg.AsyncConnection[Any], *, tenant: str, connection_id: str) -> None:
    """Hold this connection's refresh for the rest of the caller's transaction, across processes: two calls that both find the access token expired
    must not both spend the refresh token (a provider that rotates it accepts it once). A transaction-level advisory lock, so a dead process cannot
    leave it held; keyed by tenant and id, in a key space of its own."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"connected_apps:{tenant}:{connection_id}",))


async def touch(conn: psycopg.AsyncConnection[Any], *, tenant: str, connection_id: str) -> None:
    """Record a use, at most once a minute per connection, so a busy account is not one write per call."""
    key = _uuid(connection_id)
    if key is None:
        return
    await conn.execute(
        "UPDATE ca_connections SET last_used_at = now() WHERE tenant = %s AND id = %s "
        "AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')",
        (tenant, key),
    )


async def shares_account(conn: psycopg.AsyncConnection[Any], *, tenant: str, connection_id: str, provider_account_id: str, apps: tuple[str, ...]) -> bool:
    """Whether another connection of this tenant, anybody's, came from the same sign-in at the provider, through one of these apps. The id up to a
    `/` says who signed in (two Pages of one person on Facebook). Only yes or no: a person learns that access is still used, not by whom."""
    key = _uuid(connection_id)
    if key is None or not apps:
        return False
    cur = await conn.execute(
        "SELECT 1 FROM ca_connections WHERE tenant = %s AND split_part(provider_account_id, '/', 1) = split_part(%s, '/', 1) AND app = ANY(%s) AND id <> %s LIMIT 1",
        (tenant, provider_account_id, list(apps), key),
    )
    return await cur.fetchone() is not None


async def delete(conn: psycopg.AsyncConnection[Any], *, tenant: str, owner: str | None, connection_id: str) -> Connection | None:
    """Remove the row, and return what it was so the caller can revoke at the provider and record the event. None when there is no such
    connection of this owner's."""
    key = _uuid(connection_id)
    if key is None:
        return None
    cur = await conn.execute(
        f"DELETE FROM ca_connections WHERE tenant = %s AND id = %s AND scope = %s AND owner IS NOT DISTINCT FROM %s::text RETURNING {_COLUMNS}",
        (tenant, key, _scope_of(owner), owner),
    )
    row = await cur.fetchone()
    return _connection(row) if row else None


async def record_event(
    conn: psycopg.AsyncConnection[Any],
    *,
    tenant: str,
    connection_id: str | None,
    app: str,
    scope: Scope,
    owner: str | None,
    actor: str,
    kind: EventKind,
    detail: str | None = None,
) -> None:
    """One line of the audit trail. `detail` is a status code or an error class, never a provider's body or anything sealed."""
    if kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind {kind!r}")
    _check_owner(scope, owner)
    await conn.execute(
        "INSERT INTO ca_connection_events (tenant, connection_id, app, scope, owner, actor, kind, detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (tenant, _uuid(connection_id) if connection_id else None, app, scope, owner, actor, kind, detail[:DETAIL_MAX] if detail else None),
    )
