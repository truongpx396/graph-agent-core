"""The credential a provider call uses: the sealed access token while it is fresh, else a refresh (specs/038 US3).

A refresh is serialized per connection, inside the process (an `asyncio.Lock`) and across processes (an advisory lock held for the
transaction), and it re-reads the row once it holds the lock: whoever waited finds the token the first one stored. A provider that rotates the
refresh token is answered by storing the new one in the same transaction, before the access token is used. A refresh the provider refuses
marks the connection `needs_reconnect` and records `refresh_refused`; one it does not answer changes nothing.
"""
import asyncio
from datetime import UTC, datetime, timedelta

from connected_apps import host, store
from connected_apps.catalog import AppDefinition, OAuth2Method
from connected_apps.metrics import REFRESH
from connected_apps.providers import oauth
from connected_apps.vault import Vault, VaultCannotOpenError

# Refreshed this long before it expires: a call that starts with a token about to expire would fail halfway.
EARLY = timedelta(seconds=60)
_locks: dict[str, asyncio.Lock] = {}


class NeedsReconnectError(Exception):
    """The connection cannot be used until the person connects it again (the provider refused a refresh, or no key opens its secret)."""


def _fresh(credentials: store.Credentials, now: datetime) -> bool:
    return credentials.sealed_access_token is not None and credentials.access_expires_at is not None and credentials.access_expires_at - EARLY > now


async def credential(tenant: str, connection: store.Connection, entry: AppDefinition) -> str:
    """The token to call the provider with. Raises NeedsReconnectError, or oauth.ProviderError when the provider did not answer a refresh."""
    vault = Vault.from_settings(host.settings())
    async with host.connection() as conn:
        credentials = await store.credentials(conn, tenant=tenant, connection_id=connection.id)
    if credentials is None:
        raise NeedsReconnectError
    try:
        if not isinstance(entry.method, OAuth2Method):
            return vault.open(credentials.sealed_secret)[0]  # a pasted secret is the credential itself
        if _fresh(credentials, datetime.now(UTC)):
            return vault.open(credentials.sealed_access_token or b"")[0]
        async with _locks.setdefault(connection.id, asyncio.Lock()):
            return await _refresh(tenant, connection, entry, entry.method, vault)
    except VaultCannotOpenError:
        await needs_reconnect(tenant, connection, "vault_cannot_open")
        raise NeedsReconnectError from None


async def _refresh(tenant: str, connection: store.Connection, entry: AppDefinition, method: OAuth2Method, vault: Vault) -> str:
    settings = host.settings()
    client = settings.client_for(method.provider)
    if client is None:
        raise oauth.ProviderError(method.provider, "unavailable")
    async with host.connection() as conn:
        await store.lock_connection(conn, tenant=tenant, connection_id=connection.id)
        credentials = await store.credentials(conn, tenant=tenant, connection_id=connection.id)
        if credentials is None:
            raise NeedsReconnectError
        if _fresh(credentials, datetime.now(UTC)):  # refreshed by whoever held the lock before us
            return vault.open(credentials.sealed_access_token or b"")[0]
        refresh_token = vault.open(credentials.sealed_secret)[0]
        try:
            tokens = await oauth.refresh(
                method.provider, refresh_token=refresh_token, client_id=client[0], client_secret=client[1].get_secret_value(),
                transport=host.transport(), timeout=settings.connected_apps_timeout_seconds,
            )
        except oauth.ProviderError as exc:
            REFRESH.add(1, {"app": entry.id, "outcome": exc.failure})
            if exc.failure != "refused":
                raise
            # Marked on this transaction, and the block LEFT normally so the mark commits: raising inside it would roll the mark back.
            await store.mark_needs_reconnect(conn, tenant=tenant, connection_id=connection.id)
            await store.record_event(conn, tenant=tenant, connection_id=connection.id, app=entry.id, scope=connection.scope,
                                     owner=connection.owner, actor="system", kind="refresh_refused", detail=f"HTTP {exc.status}" if exc.status else None)
            tokens = None
        if tokens is None:
            access = ""
        else:
            access = str(tokens.get("access_token") or "")
            if not access:
                raise oauth.ProviderError(method.provider, "refused")
            rotated = tokens.get("refresh_token")
            sealed_secret, key_id = vault.seal(str(rotated)) if rotated else vault.seal(refresh_token)
            expires_in = tokens.get("expires_in")
            expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_in)) if isinstance(expires_in, int | float) else None
            await store.replace_credentials(conn, tenant=tenant, connection_id=connection.id, sealed_secret=sealed_secret, secret_key_id=key_id,
                                            sealed_access_token=vault.seal(access)[0], access_expires_at=expires_at)
    if not access:
        raise NeedsReconnectError
    REFRESH.add(1, {"app": entry.id, "outcome": "refreshed"})
    return access


async def needs_reconnect(tenant: str, connection: store.Connection, detail: str) -> None:
    """Mark the account and record why, in one transaction."""
    async with host.connection() as conn:
        await store.mark_needs_reconnect(conn, tenant=tenant, connection_id=connection.id)
        await store.record_event(conn, tenant=tenant, connection_id=connection.id, app=connection.app, scope=connection.scope,
                                 owner=connection.owner, actor="system", kind="refresh_refused", detail=detail)
