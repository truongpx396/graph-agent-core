"""Connecting an account: the OAuth flow and the pasted secret (specs/038 US2; research.md R5, R7; contracts/http-api.md "Connecting").

**The OAuth flow is bound to the browser that started it.** `start_connect` gives the host an authorize URL and a random cookie value to set
(`ca_flow`); the flow record keeps only the value's SHA-256. The callback must carry the same cookie, or nothing is stored. Without it,
anyone could start a connect, send the provider's consent link to a colleague, and have the colleague's mailbox saved as their own
connection (research.md R5). The flow is taken from the store with get-and-delete, so a replayed callback finds nothing.

**Who the connection belongs to comes from the flow record**, written while the person was signed in: the callback itself carries no identity.

**One sign-in can give several accounts** (the Pages a person manages on Facebook). With one there is nothing to ask. With more, the callback keeps them
sealed in the flow store under a random `choose` key, for as long as a flow lasts, and stores no connection: `choices` lists their names to the person who
started it, and `choose` stores the one they pick. The key alone opens nothing, because the caller must be that same person.

Nothing is stored on any failure, and no failure says more than its kind: a provider's error body can echo the code it refused.
"""
import dataclasses
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from connected_apps import host, manage, store
from connected_apps.catalog import (
    AppDefinition,
    OAuth2Method,
    SecretMethod,
    is_configured,
)
from connected_apps.host import Identity
from connected_apps.http import offered_app
from connected_apps.metrics import CONNECT
from connected_apps.providers import (
    CHECK_SECRET,
    IDENTIFY,
    AccountInfo,
    SecretRefusedError,
    oauth,
)
from connected_apps.scrub import get_logger
from connected_apps.vault import Vault

logger = get_logger(__name__)

ConnectError = Literal["denied", "expired", "browser_mismatch", "provider_error", "other_account", "nothing_shared"]
COOKIE_NAME = "ca_flow"
COOKIE_PATH = "/v1/apps/oauth/"
SECRET_MAX = 512
DEFAULT_RETURN = "/#/apps"
_CHOICE = "choice:"  # kept beside the flows, whose keys are bare: a `choose` key sent as a `state` finds nothing


class ConnectRefusedError(Exception):
    """The connect cannot start. `status` is what a host answers: 403 (not allowed), 409 (this app or scope cannot), 422 (bad input)."""

    def __init__(self, status: Literal[403, 409, 422], message: str) -> None:
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Started:
    authorize_url: str
    cookie: str  # the value of `ca_flow`, for the host to set (HttpOnly, Secure, SameSite=Lax, Path=COOKIE_PATH, Max-Age=the flow's TTL)
    cookie_max_age: int


@dataclass(frozen=True)
class Completed:
    return_to: str
    app: str | None
    error: ConnectError | None
    connection: store.Connection | None = None
    choose: str | None = None  # the sign-in gave several accounts: what `choices` and `choose` take

    def redirect(self) -> str:
        """`return_to` with the outcome added to its fragment's query (`/#/apps/gmail?connected=gmail`): the web client names its pages in the fragment."""
        if self.choose:
            outcome = f"choose={self.choose}&app={self.app}"
        else:
            outcome = f"connect_error={self.error}" if self.error else f"connected={self.app or ''}"
        base, hash_mark, fragment = self.return_to.partition("#")
        if hash_mark:
            joiner = "&" if "?" in fragment else "?"
            return f"{base}#{fragment}{joiner}{outcome}"
        joiner = "&" if "?" in base else "?"
        return f"{base}{joiner}{outcome}"


def local_path(return_to: str) -> bool:
    """A path on this site: starts with one `/`, no backslash, no scheme. Anything else would make the callback an open redirect."""
    return (
        return_to.startswith("/") and not return_to.startswith("//") and "\\" not in return_to and len(return_to) <= 500
        and all(32 < ord(ch) < 127 for ch in return_to)
    )


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _check_may_connect(identity: Identity, entry: AppDefinition, scope: str, return_to: str) -> None:
    if identity.system_run:
        raise ConnectRefusedError(403, "A run with no person behind it cannot connect an account.")
    if scope not in entry.scopes_allowed:
        raise ConnectRefusedError(409, f"{entry.name} can only be connected for {' or '.join(sorted(entry.scopes_allowed))}.")
    if scope == "team" and not identity.can_manage_team:
        raise ConnectRefusedError(403, "Only the people your administrator named can connect an account for the team.")
    if not is_configured(entry, host.settings()):
        raise ConnectRefusedError(409, f"{entry.name} is not set up here yet.")
    if not local_path(return_to):
        raise ConnectRefusedError(422, "return_to must be a path on this site.")


class _OtherAccountError(Exception):
    """A reconnect came back signed in to another account than the one being reconnected."""


async def start_connect(identity: Identity, app_id: str, scope: Literal["personal", "team"], return_to: str) -> Started:
    return await _start(identity, app_id, scope, return_to)


async def start_reconnect(identity: Identity, connection_id: str, return_to: str) -> Started:
    """The sign-in again, for this account: the callback gives this row its new credentials, and refuses another account's (FR-014)."""
    async with host.connection() as conn:
        found = await manage.mine(conn, identity, connection_id)
    return await _start(identity, found.app, found.scope, return_to, again=found)


async def _start(identity: Identity, app_id: str, scope: Literal["personal", "team"], return_to: str, again: store.Connection | None = None) -> Started:
    settings = host.settings()
    entry = offered_app(app_id, settings)
    _check_may_connect(identity, entry, scope, return_to)
    if not isinstance(entry.method, OAuth2Method):
        raise ConnectRefusedError(409, f"{entry.name} is connected with a {entry.method.field_label.lower()}, not a sign-in page.")
    client = settings.client_for(entry.method.provider)
    if client is None:  # is_configured checked it; kept so the types say so
        raise ConnectRefusedError(409, f"{entry.name} is not set up here yet.")
    state, verifier, cookie = secrets.token_urlsafe(32), oauth.new_verifier(), secrets.token_urlsafe(32)
    record = {
        "tenant": identity.tenant, "principal": identity.principal, "app": entry.id, "scope": scope, "reconnect": again.id if again else None,
        "account": again.provider_account_id if again else None,
        "verifier": verifier, "cookie_hash": _hash(cookie), "return_to": return_to, "created_at": datetime.now(UTC).isoformat(),
    }
    ttl = settings.connected_apps_flow_ttl_seconds
    await host.flows().put(state, json.dumps(record), ttl)
    hint = oauth.PROVIDERS[entry.method.provider].account_hint
    known = {hint: again.provider_account_id.partition("/")[0]} if again and hint else {}
    url = oauth.authorize_url(
        entry.method.provider, client_id=client[0], redirect_uri=settings.redirect_uri, scopes=entry.method.scopes, state=state,
        verifier=verifier, extra={**entry.method.extra_authorize_params, **known}, user_scopes=entry.method.user_scopes,
    )
    return Started(authorize_url=url, cookie=cookie, cookie_max_age=ttl)


async def complete_connect(query: dict[str, str], cookie: str | None) -> Completed:
    """The provider's redirect back. Always answers with where to send the browser; stores a connection only when every check passes."""
    state = query.get("state", "")
    raw = await host.flows().take(state) if state else None
    if raw is None:
        return Completed(DEFAULT_RETURN, None, "expired")
    record = json.loads(raw)
    return_to = record["return_to"] if local_path(record.get("return_to", "")) else DEFAULT_RETURN
    app_id = record["app"]
    settings = host.settings()
    if datetime.fromisoformat(record["created_at"]) + timedelta(seconds=settings.connected_apps_flow_ttl_seconds) < datetime.now(UTC):
        return _failed(return_to, app_id, "expired")
    # Constant time, so the comparison cannot be timed out of the server one character at a time.
    if not cookie or not hmac.compare_digest(_hash(cookie), record["cookie_hash"]):
        return _failed(return_to, app_id, "browser_mismatch")
    if "error" in query:
        return _failed(return_to, app_id, "denied" if query["error"] == "access_denied" else "provider_error")
    code = query.get("code", "")
    identify = IDENTIFY.get(app_id)
    try:
        entry = offered_app(app_id, settings)
    except LookupError:
        return _failed(return_to, app_id, "provider_error")
    client = settings.client_for(entry.method.provider) if isinstance(entry.method, OAuth2Method) else None
    if not code or identify is None or client is None or not isinstance(entry.method, OAuth2Method):
        return _failed(return_to, app_id, "provider_error")
    try:
        tokens = await oauth.exchange_code(
            entry.method.provider, code=code, redirect_uri=settings.redirect_uri, verifier=record["verifier"], client_id=client[0],
            client_secret=client[1].get_secret_value(), transport=host.transport(), timeout=settings.connected_apps_timeout_seconds,
        )
        found = await identify(tokens, host.transport(), settings.connected_apps_timeout_seconds)
    except oauth.ProviderError as exc:
        logger.warning("connected_apps: %s connect failed: %s", app_id, exc)
        return _failed(return_to, app_id, "provider_error")
    accounts = found if isinstance(found, tuple) else (found,)
    if len(accounts) > 1 and record["reconnect"]:  # which one is already known
        accounts = tuple(one for one in accounts if one.provider_account_id == record["account"]) or accounts[:1]
    if not accounts:
        return _failed(return_to, app_id, "nothing_shared")
    if len(accounts) > 1:
        return Completed(return_to, app_id, None, choose=await _keep(record, accounts))
    # Who started it, from the record. May they connect for the team was decided when it started (`_check_may_connect`).
    identity = Identity(tenant=record["tenant"], principal=record["principal"], can_manage_team=False)
    try:
        connection = await _save(identity, entry, record["scope"], accounts[0], again=record["reconnect"])
    except _OtherAccountError:
        return _failed(return_to, app_id, "other_account")
    except manage.AccountNotFoundError:  # disconnected while the person was signing in: saving it now would bring it back
        return _failed(return_to, app_id, "expired")
    CONNECT.add(1, {"app": app_id, "method": "oauth2", "outcome": "connected"})
    return Completed(return_to, app_id, None, connection)


async def _keep(record: dict[str, str], accounts: tuple[AccountInfo, ...]) -> str:
    settings, key = host.settings(), secrets.token_urlsafe(32)
    sealed, _ = Vault.from_settings(settings).seal(json.dumps([dataclasses.asdict(one) | {"access_expires_at": None} for one in accounts]))
    kept = {name: record[name] for name in ("tenant", "principal", "app", "scope")} | {"accounts": sealed.decode("ascii")}
    await host.flows().put(_CHOICE + key, json.dumps(kept), settings.connected_apps_flow_ttl_seconds)
    return key


def _kept(identity: Identity, app_id: str, raw: str | None) -> tuple[Literal["personal", "team"], dict[str, AccountInfo]]:
    """The scope, and the accounts by id. One answer for a key that ran out, was used, or is somebody else's: it must not say which."""
    record = json.loads(raw) if raw else {}
    if (record.get("tenant"), record.get("principal"), record.get("app")) != (identity.tenant, identity.principal, app_id):
        raise manage.AccountNotFoundError(app_id)
    opened = json.loads(Vault.from_settings(host.settings()).open(record["accounts"].encode("ascii"))[0])
    accounts = [AccountInfo(**one | {"granted_scopes": tuple(one["granted_scopes"])}) for one in opened]
    return record["scope"], {one.provider_account_id: one for one in accounts}


async def choices(identity: Identity, app_id: str, key: str) -> tuple[tuple[str, str], ...]:
    """(id, name) of each account the sign-in gave."""
    _, accounts = _kept(identity, app_id, await host.flows().peek(_CHOICE + key))
    return tuple((one.provider_account_id, one.display_name) for one in accounts.values())


async def choose(identity: Identity, app_id: str, key: str, account_id: str) -> store.Connection:
    """Store the one the person picked. The key is spent, and with it the credentials of the others."""
    scope, accounts = _kept(identity, app_id, await host.flows().peek(_CHOICE + key))
    if account_id not in accounts:
        raise manage.AccountNotFoundError(account_id)
    entry = offered_app(app_id, host.settings())
    _check_may_connect(identity, entry, scope, DEFAULT_RETURN)
    if await host.flows().take(_CHOICE + key) is None:  # a second click got here first
        raise manage.AccountNotFoundError(account_id)
    connection = await _save(identity, entry, scope, accounts[account_id])
    CONNECT.add(1, {"app": app_id, "method": "oauth2", "outcome": "connected"})
    return connection


def _failed(return_to: str, app_id: str, error: ConnectError) -> Completed:
    CONNECT.add(1, {"app": app_id, "method": "oauth2", "outcome": "refused" if error in ("denied", "browser_mismatch", "expired", "other_account", "nothing_shared") else "failed"})
    return Completed(return_to, app_id, error)


async def connect_secret(identity: Identity, app_id: str, scope: Literal["personal", "team"], secret: str) -> store.Connection:
    """A pasted secret (a Telegram bot token): checked with the provider first, stored only if it is accepted."""
    settings = host.settings()
    entry = offered_app(app_id, settings)
    _check_may_connect(identity, entry, scope, DEFAULT_RETURN)
    if not isinstance(entry.method, SecretMethod):
        raise ConnectRefusedError(409, f"{entry.name} is connected through its sign-in page, not a pasted secret.")
    secret = secret.strip()
    if not 1 <= len(secret) <= SECRET_MAX:
        raise ConnectRefusedError(422, f"The {entry.method.field_label.lower()} is 1 to {SECRET_MAX} characters.")
    check = CHECK_SECRET.get(entry.id)
    if check is None:
        raise ConnectRefusedError(409, f"{entry.name} is not set up here yet.")
    try:
        account = await check(secret, host.transport(), settings.connected_apps_timeout_seconds)
    except SecretRefusedError as exc:
        CONNECT.add(1, {"app": entry.id, "method": "secret", "outcome": "refused"})
        raise ConnectRefusedError(422, str(exc) or f"{entry.name} did not accept this {entry.method.field_label.lower()}.") from None
    except oauth.ProviderError:
        CONNECT.add(1, {"app": entry.id, "method": "secret", "outcome": "failed"})
        raise ConnectRefusedError(409, f"{entry.name} did not answer. Try again in a moment.") from None
    connection = await _save(identity, entry, scope, account)
    CONNECT.add(1, {"app": entry.id, "method": "secret", "outcome": "connected"})
    return connection


async def _save(identity: Identity, entry: AppDefinition, scope: str, account: AccountInfo, again: str | None = None) -> store.Connection:
    """Seal and store, and make it the one in use when the person (or the team) had none for this app. One transaction with its event."""
    vault = Vault.from_settings(host.settings())
    sealed_secret, key_id = vault.seal(account.secret)
    sealed_access = vault.seal(account.access_token)[0] if account.access_token else None
    owner = identity.principal if scope == "personal" else None
    async with host.connection() as conn:
        if again is not None:
            kept = await store.get_for_owner(conn, tenant=identity.tenant, principal=identity.principal, connection_id=again)
            if kept is None:
                raise manage.AccountNotFoundError(again)
            if kept.provider_account_id != account.provider_account_id:
                raise _OtherAccountError
        connection, created = await store.upsert_connection(
            conn, tenant=identity.tenant, app=entry.id, scope="personal" if owner else "team", owner=owner,
            provider_account_id=account.provider_account_id, display_name=account.display_name, granted_scopes=account.granted_scopes,
            sealed_secret=sealed_secret, secret_key_id=key_id, sealed_access_token=sealed_access, access_expires_at=account.access_expires_at,
            created_by=identity.principal,
        )
        siblings = [c for c in await store.list_visible(conn, tenant=identity.tenant, principal=identity.principal)
                    if c.app == entry.id and c.scope == connection.scope]
        if not any(c.in_use for c in siblings):
            await store.choose_in_use(conn, tenant=identity.tenant, owner=owner, connection_id=connection.id)
            connection = dataclasses.replace(connection, in_use=True)
        await store.record_event(
            conn, tenant=identity.tenant, connection_id=connection.id, app=entry.id, scope=connection.scope, owner=owner,
            actor=identity.principal, kind="connected" if created else "reconnected",
        )
    return connection
