"""Managing an account that is already connected: rename it, choose it, disconnect it (specs/038 US5; contracts/http-api.md "Managing").
Reconnecting is a connect that ends on the same row, so it is in `flows.py`.

**Whose account it is comes first.** `mine` answers an account this person may change, and raises the same `AccountNotFoundError` for one that does
not exist, one of another person or tenant, and the team's when they may not manage it: the answer must not say which.

**Disconnecting withdraws the access at the provider, then forgets it here.** In that order: a crash between the two leaves a row whose next call says
"reconnect", while the other order leaves access open at the provider with nothing here that remembers it. The credentials go even when the provider
does not answer.
"""
from dataclasses import dataclass
from typing import Any, Literal

import psycopg

from connected_apps import host, store, tokens
from connected_apps.catalog import OAuth2Method, all_apps, app
from connected_apps.host import Identity
from connected_apps.http import offered_app
from connected_apps.metrics import REVOKE
from connected_apps.providers import oauth
from connected_apps.scrub import get_logger
from connected_apps.vault import Vault, VaultCannotOpenError

logger = get_logger(__name__)


class AccountNotFoundError(LookupError):
    """There is no such account for this person to change. A host answers 404."""


class KeepName:
    """The label was not in the request, which is not the same as `None` (go back to the provider's name)."""


KEEP_NAME = KeepName()


@dataclass(frozen=True)
class Disconnected:
    revoked_at_provider: bool | None  # True: withdrawn. False: the provider did not confirm it. None: it was not asked, see below
    # Another account here still acts through the same sign-in, and this provider withdraws all of them at once (Google): access was left in place.
    still_used: bool = False


async def mine(conn: psycopg.AsyncConnection[Any], identity: Identity, connection_id: str) -> store.Connection:
    found = await store.get_for_owner(conn, tenant=identity.tenant, principal=identity.principal, connection_id=connection_id)
    if found is None or identity.system_run or (found.scope == "team" and not identity.can_manage_team):
        raise AccountNotFoundError(connection_id)
    return found


async def change(identity: Identity, connection_id: str, *, label: str | KeepName | None = KEEP_NAME, choose: bool = False) -> store.Connection:
    """Rename the account, make it the one the agent uses, or both. Raises ValueError for a name that is not 1 to 60 characters."""
    async with host.connection() as conn:
        found = await mine(conn, identity, connection_id)
        offered_app(found.app, host.settings())
        if not isinstance(label, KeepName) and label != found.label:
            await store.rename(conn, tenant=identity.tenant, owner=found.owner, connection_id=found.id, label=label)
            await _event(conn, identity, found, "renamed")
        if choose and not found.in_use:
            await store.choose_in_use(conn, tenant=identity.tenant, owner=found.owner, connection_id=found.id)
            await _event(conn, identity, found, "chosen")
        return await mine(conn, identity, connection_id)


async def disconnect(identity: Identity, connection_id: str) -> Disconnected:
    """Also for an app the deployment no longer offers: its credentials are still here, and still open the account."""
    async with host.connection() as conn:
        found = await mine(conn, identity, connection_id)
        sealed = await store.credentials(conn, tenant=identity.tenant, connection_id=found.id)
        shares = await store.shares_account(
            conn, tenant=identity.tenant, connection_id=found.id, provider_account_id=found.provider_account_id, apps=_same_sign_in(found.app))
    result = await _withdraw(identity.tenant, found, sealed, shares=shares)
    async with host.connection() as conn:
        if await store.delete(conn, tenant=identity.tenant, owner=found.owner, connection_id=found.id) is None:
            raise AccountNotFoundError(connection_id)  # a second click got here first
        await _event(conn, identity, found, "disconnected")
        if result.revoked_at_provider is False:
            await _event(conn, identity, found, "revoke_failed")
        await _use_another(conn, identity, found)
    outcome = {True: "revoked", False: "failed", None: "none"}[result.revoked_at_provider]
    REVOKE.add(1, {"app": found.app, "outcome": outcome})
    return result


def _same_sign_in(app_id: str) -> tuple[str, ...]:
    """The apps whose access goes when this one's is withdrawn: the provider's, when it withdraws everything a person granted at once."""
    entry = app(app_id)
    if entry is None or not isinstance(entry.method, OAuth2Method) or not oauth.PROVIDERS[entry.method.provider].revokes_everything:
        return ()
    return tuple(one.id for one in all_apps() if isinstance(one.method, OAuth2Method) and one.method.provider == entry.method.provider)


async def _withdraw(tenant: str, found: store.Connection, sealed: store.Credentials | None, *, shares: bool) -> Disconnected:
    entry = app(found.app)
    if entry is None or not isinstance(entry.method, OAuth2Method):
        return Disconnected(None)  # a pasted secret is withdrawn where it was made
    if shares:
        return Disconnected(None, still_used=True)
    settings = host.settings()
    client = settings.client_for(entry.method.provider)
    token = None
    try:
        if oauth.PROVIDERS[entry.method.provider].revokes == "app":
            token = ""  # the client's own: `oauth.revoke` makes it
        elif oauth.PROVIDERS[entry.method.provider].revokes == "access":
            token = await tokens.credential(tenant, found, entry)  # renewed when it ran out: a dead one withdraws nothing, and the refresh token would live on
        elif sealed:
            token = Vault.from_settings(settings).open(sealed.sealed_secret)[0]
    except (VaultCannotOpenError, tokens.NeedsReconnectError, oauth.ProviderError):
        pass  # nothing to withdraw it with
    if token is None:
        return Disconnected(revoked_at_provider=False)
    revoked = await oauth.revoke(
        entry.method.provider, token=token, client_id=client[0] if client else "", client_secret=client[1].get_secret_value() if client else "",
        transport=host.transport(), timeout=settings.connected_apps_timeout_seconds, account=found.provider_account_id.partition("/")[0],
    )
    if revoked is False:
        logger.warning("connected_apps: %s did not confirm that access was withdrawn", entry.id)
    return Disconnected(revoked)


async def _use_another(conn: psycopg.AsyncConnection[Any], identity: Identity, gone: store.Connection) -> None:
    """The account that was in use is gone: use the person's next one. With none in use the agent would say the app is not connected, or act through
    the team's account, while the person looks at an account of their own. A paused call still names the old one, so it is refused, not redirected."""
    if not gone.in_use:
        return
    left = [c for c in await store.list_visible(conn, tenant=identity.tenant, principal=identity.principal) if c.app == gone.app and c.scope == gone.scope]
    if left:
        await store.choose_in_use(conn, tenant=identity.tenant, owner=gone.owner, connection_id=left[0].id)
        await _event(conn, identity, left[0], "chosen")


async def _event(conn: psycopg.AsyncConnection[Any], identity: Identity, about: store.Connection,
                 kind: Literal["renamed", "chosen", "disconnected", "revoke_failed"]) -> None:
    await store.record_event(conn, tenant=identity.tenant, connection_id=about.id, app=about.app, scope=about.scope, owner=about.owner,
                             actor=identity.principal, kind=kind)
