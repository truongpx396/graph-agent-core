"""An in-memory store, flow store and test catalog for the package's flow tests: what `store` does, without SQL (the SQL is
tests/test_store.py's and the host's real-Postgres test's). It keeps the rules the tests lean on: tenant and owner scoping, the account's
unique key, one connection in use per owner per app."""
import dataclasses
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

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

# Fake, and assembled at run time: a whole token-shaped literal trips the host's secret scanning.
GOOGLE_ACCESS = "ya29" + ".a0AfH6SMBfakeaccesstoken0123456789"
GOOGLE_REFRESH = "1/" + "/0gfakerefreshtoken0123456789abcdef"
TELEGRAM_TOKEN = "123456789" + ":AAHfakebottokenabcdefghijklmnopqrstu"


class Search(BaseModel):
    query: str = Field(max_length=100)


MAIL = AppDefinition(
    id="mail", name="Mail", category="Communication", description="Email.", logo="mail.svg", tool_prefix="MAIL_",
    method=OAuth2Method(provider="google", scopes=("mail.read", "mail.send")), scopes_allowed=frozenset({"personal", "team"}),
    tools=(ToolDefinition("MAIL_SEARCH", "Search", "Search.", "read_only", Search, frozenset({"mail.read"})),),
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

    async def record_event(self, conn, **event):
        self.events.append(event)

    def install(self, monkeypatch) -> None:
        for name in ("upsert_connection", "list_visible", "choose_in_use", "record_event"):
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
