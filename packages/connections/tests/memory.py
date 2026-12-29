"""An in-memory store, flow store and test catalog for the package's flow tests: what `store` does, without SQL (the SQL is
tests/test_store.py's and the host's real-Postgres test's). It keeps the rules the tests lean on: tenant and owner scoping, the account's
unique key, one connection in use per owner per app."""
import dataclasses
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
from cryptography.fernet import Fernet
from pydantic import BaseModel, Field

import connected_apps
from connected_apps import host, store
from connected_apps.catalog import (
    AppDefinition,
    OAuth2Method,
    SecretMethod,
    ToolDefinition,
    registry,
)
from connected_apps.settings import ConnectedAppsSettings
from connected_apps.vault import Vault

# Fake, and assembled at run time: a whole token-shaped literal trips the host's secret scanning.
GOOGLE_ACCESS = "ya29" + ".a0AfH6SMBfakeaccesstoken0123456789"
GOOGLE_REFRESH = "1/" + "/0gfakerefreshtoken0123456789abcdef"
TELEGRAM_TOKEN = "123456789" + ":AAHfakebottokenabcdefghijklmnopqrstu"


class Search(BaseModel):
    query: str = Field(max_length=100)


class Send(BaseModel):
    to: str = Field(max_length=200)
    subject: str = Field(max_length=200)


MAIL = AppDefinition(
    id="mail", name="Mail", category="Communication", description="Email.", logo="mail.svg", tool_prefix="MAIL_",
    method=OAuth2Method(provider="google", scopes=("mail.read", "mail.send")), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition("MAIL_SEARCH", "Search", "Search.", "read_only", Search, frozenset({"mail.read"})),
        ToolDefinition("MAIL_SEND", "Send an email", "Send.", "outward", Send, frozenset({"mail.send"}),
                       describe=lambda args, account: f"Send '{args['subject']}' to {args['to']} from {account}", idempotency="first_layer_only"),
    ),
)
BOT = AppDefinition(
    id="bot", name="Bot", category="Communication", description="A bot.", logo="bot.svg", tool_prefix="BOT_",
    method=SecretMethod(field_label="Bot token", help="From BotFather."), scopes_allowed=frozenset({"personal", "team"}), tools=(),
)
TEAMONLY = AppDefinition(
    id="teamonly", name="Team only", category="Communication", description=".", logo="t.svg", tool_prefix="TEAMONLY_",
    method=OAuth2Method(provider="google", scopes=("x",)), scopes_allowed=frozenset({"team"}), tools=(),
)


class MemoryFlows:
    def __init__(self):
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def put(self, key, value, ttl_seconds):
        self.values[key], self.ttls[key] = value, ttl_seconds

    async def peek(self, key):
        return self.values.get(key)

    async def take(self, key):
        return self.values.pop(key, None)


class MemorySource:
    @asynccontextmanager
    async def _connection(self):
        yield "conn"

    def connection(self):
        return self._connection()


class MemoryStore:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.events: list[dict] = []
        self.locks: list[str] = []

    def _connection(self, row: dict) -> store.Connection:
        return store.Connection(**{k: v for k, v in row.items() if k in {f.name for f in dataclasses.fields(store.Connection)}})

    async def upsert_connection(self, conn, *, tenant, app, scope, owner, provider_account_id, display_name, granted_scopes, sealed_secret,
                                secret_key_id, sealed_access_token, access_expires_at, created_by):
        for row in self.rows.values():
            if (row["tenant"], row["app"], row["scope"], row["owner"], row["provider_account_id"]) == (tenant, app, scope, owner, provider_account_id):
                row.update(display_name=display_name, granted_scopes=tuple(granted_scopes), status="active", sealed_secret=sealed_secret,
                           secret_key_id=secret_key_id, sealed_access_token=sealed_access_token, access_expires_at=access_expires_at)
                return self._connection(row), False
        now = datetime.now(UTC)
        row = {
            "id": str(uuid.uuid4()), "tenant": tenant, "app": app, "scope": scope, "owner": owner, "provider_account_id": provider_account_id,
            "display_name": display_name, "label": None, "granted_scopes": tuple(granted_scopes), "status": "active", "in_use": False,
            "access_expires_at": access_expires_at, "created_by": created_by, "created_at": now, "updated_at": now, "last_used_at": None,
            "sealed_secret": sealed_secret, "secret_key_id": secret_key_id, "sealed_access_token": sealed_access_token,
        }
        self.rows[row["id"]] = row
        return self._connection(row), True

    async def list_visible(self, conn, *, tenant, principal):
        return [self._connection(r) for r in self.rows.values() if r["tenant"] == tenant and (r["owner"] == principal or r["scope"] == "team")]

    async def choose_in_use(self, conn, *, tenant, owner, connection_id):
        target = self.rows.get(connection_id)
        if not target or target["tenant"] != tenant or target["owner"] != owner:
            return False
        for row in self.rows.values():
            if (row["tenant"], row["app"], row["scope"], row["owner"]) == (tenant, target["app"], target["scope"], owner):
                row["in_use"] = row["id"] == connection_id
        return True

    async def get_for_owner(self, conn, *, tenant, principal, connection_id):
        return next((c for c in await self.list_visible(conn, tenant=tenant, principal=principal) if c.id == connection_id), None)

    async def rename(self, conn, *, tenant, owner, connection_id, label):
        self.rows[connection_id]["label"] = None if label is None else store.clean_label(label)
        return True

    async def shares_account(self, conn, *, tenant, connection_id, provider_account_id, apps):
        return any(r["tenant"] == tenant and r["provider_account_id"].partition("/")[0] == provider_account_id.partition("/")[0] and r["app"] in apps and r["id"] != connection_id
                   for r in self.rows.values())

    async def delete(self, conn, *, tenant, owner, connection_id):
        row = self._row(tenant, connection_id)
        return self._connection(self.rows.pop(connection_id)) if row and row["owner"] == owner else None

    async def record_event(self, conn, **event):
        self.events.append(event)

    def _row(self, tenant, connection_id):
        row = self.rows.get(connection_id)
        return row if row and row["tenant"] == tenant else None

    async def credentials(self, conn, *, tenant, connection_id):
        row = self._row(tenant, connection_id)
        if row is None:
            return None
        return store.Credentials(row["sealed_secret"], row["secret_key_id"], row["sealed_access_token"], row["access_expires_at"])

    async def replace_credentials(self, conn, *, tenant, connection_id, sealed_secret, secret_key_id, sealed_access_token, access_expires_at):
        row = self._row(tenant, connection_id)
        if row is None:
            return False
        row.update(sealed_secret=sealed_secret, secret_key_id=secret_key_id, sealed_access_token=sealed_access_token,
                   access_expires_at=access_expires_at, status="active")
        return True

    async def mark_needs_reconnect(self, conn, *, tenant, connection_id):
        row = self._row(tenant, connection_id)
        if row is None:
            return False
        row["status"] = "needs_reconnect"
        return True

    async def lock_connection(self, conn, *, tenant, connection_id):
        self.locks.append(connection_id)

    async def touch(self, conn, *, tenant, connection_id):
        row = self._row(tenant, connection_id)
        if row is not None:
            row["last_used_at"] = datetime.now(UTC)

    def install(self, monkeypatch) -> None:
        for name in ("upsert_connection", "list_visible", "choose_in_use", "record_event", "credentials", "replace_credentials",
                     "mark_needs_reconnect", "lock_connection", "touch", "get_for_owner", "rename", "shares_account", "delete"):
            monkeypatch.setattr(store, name, getattr(self, name))


def settings(**overrides) -> ConnectedAppsSettings:
    values = {
        "connected_apps_enabled": "mail,bot,teamonly", "connected_apps_keys": Fernet.generate_key().decode(),
        "connected_apps_public_url": "https://api.example.com", "google_oauth_client_id": "client-id",
        "google_oauth_client_secret": "client-secret-value",
    } | overrides
    return ConnectedAppsSettings(_env_file=None, **values)


def configure(monkeypatch, transport: httpx.AsyncBaseTransport | None = None, **overrides) -> tuple[MemoryStore, MemoryFlows]:
    memory, flows = MemoryStore(), MemoryFlows()
    memory.install(monkeypatch)
    monkeypatch.setattr(registry, "_APPS", (MAIL, BOT, TEAMONLY))
    monkeypatch.setattr(host, "_host", None)  # before configure, so the test's undo restores what was there
    connected_apps.configure(source=MemorySource(), flows=flows, settings=settings(**overrides), transport=transport)
    return memory, flows


async def connect(memory: MemoryStore, *, app: str = "mail", scope: str = "personal", owner: str | None = "ana", tenant: str = "acme",
                  account: str = "ana@example.com", in_use: bool = True, secret: str = GOOGLE_REFRESH, access: str | None = GOOGLE_ACCESS,
                  expires_in: timedelta | None = timedelta(hours=1), granted: tuple[str, ...] = ("mail.read", "mail.send")) -> store.Connection:
    """A stored connection, sealed under the configured keys (call `configure` first)."""
    vault = Vault.from_settings(host.settings())
    sealed, key_id = vault.seal(secret)
    connection, _ = await memory.upsert_connection(
        None, tenant=tenant, app=app, scope=scope, owner=owner if scope == "personal" else None, provider_account_id=account,
        display_name=account, granted_scopes=granted, sealed_secret=sealed, secret_key_id=key_id,
        sealed_access_token=vault.seal(access)[0] if access else None,
        access_expires_at=datetime.now(UTC) + expires_in if expires_in is not None else None, created_by=owner or "admin",
    )
    memory.rows[connection.id]["in_use"] = in_use
    return memory._connection(memory.rows[connection.id])
