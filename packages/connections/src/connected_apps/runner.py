"""One tool call through a connected account (specs/038 US3): the account checked again, the credential, the provider, then scrub and bound.

The host recorded which account a person saw when it approved a write; `run` acts on that one and refuses `account_changed` when it is no longer
in use, so an approval never runs on an account nobody looked at. Only a provider's *answer* becomes a refusal (`ProviderError`): a write that timed out
or lost its connection raises `OutcomeUnknownError`, because it may have reached the provider and "nothing was done" would be a lie (the host surfaces
it as a write that may have run: `MutatingToolTimedOutError`). The text is scrubbed before it is cut, so a cut can never leave half a token unscrubbed.
"""
import time
import uuid
from dataclasses import dataclass, field
from functools import partial

import httpx
from pydantic import BaseModel

from connected_apps import accounts, host, store, tokens
from connected_apps.catalog import AppDefinition, Source, ToolDefinition, registry
from connected_apps.host import Identity
from connected_apps.metrics import TOOL_CALLS, TOOL_SECONDS
from connected_apps.providers import (
    CARRYING_RUNNERS,
    MCP_RUNNERS,
    TOOL_RUNNERS,
    OutcomeUnknownError,
    SourceError,
    ToolRunner,
    oauth,
)
from connected_apps.refusals import Refused, refused
from connected_apps.scrub import scrub

# Names a call to its provider. Derived with the tenant and the connection, so a call id another tenant's model happened to be given names another write.
_CALLS = uuid.UUID("6f3c1f0e-7f0b-5c1a-9d55-0c0a4e5b7a38")


def lookup(tool_id: str) -> tuple[AppDefinition, ToolDefinition]:
    """The app and tool of a Tool ID. A Tool ID not in the catalog is the host's bug (it only offers the catalog's tools), so it raises."""
    for entry in registry.all_apps():
        for definition in entry.tools:
            if definition.tool_id == tool_id:
                return entry, definition
    raise LookupError(f"no connected-app tool {tool_id!r}")


async def account_for(identity: Identity, app_id: str) -> store.Connection | Refused:
    entry = registry.app(app_id)
    if entry is None:
        return refused("not_connected", app_id, app_id)
    return await accounts.choose(identity, entry)


def call_key(tenant: str, connection_id: str, call_id: str) -> uuid.UUID:
    return uuid.uuid5(_CALLS, f"{tenant}/{connection_id}/{call_id}")


async def run(identity: Identity, tool_id: str, args: BaseModel, *, connection_id: str, call_id: str) -> str | Refused:
    """`call_id` is the host's id for this tool call, the same when it delivers the call again."""
    entry, definition = lookup(tool_id)
    outcome = "refused"
    try:
        result = await _run(identity, entry, definition, args, connection_id, call_id)
        if isinstance(result, str):
            outcome = "ok"
        elif result.kind in ("provider_unavailable", "provider_refused"):
            outcome = "provider_error"
        return result
    finally:
        TOOL_CALLS.add(1, {"app": entry.id, "tier": definition.tier, "outcome": outcome})


async def _run(identity: Identity, entry: AppDefinition, definition: ToolDefinition, args: BaseModel, connection_id: str, call_id: str) -> str | Refused:
    chosen = await accounts.recorded(identity, entry, connection_id)
    if isinstance(chosen, Refused):
        return chosen
    if definition.needs_scopes - set(chosen.granted_scopes):
        return refused("missing_scope", entry.id, entry.name)
    if definition.source and (carrying := CARRYING_RUNNERS.get(definition.tool_id)):
        source = await _source(identity, definition.source)
        if isinstance(source, Refused):
            return source
        try:
            result = await _call(identity, entry, definition, args, chosen, partial(carrying, source.credential), call_id)
        except SourceError as failed:
            return await _source_refused(identity, source, failed.cause)
        await _touch(identity, source.account)
        return result
    over_mcp = MCP_RUNNERS.get(entry.id, {}) if entry.id in host.settings().google_mcp_app_ids else {}
    runner = over_mcp.get(definition.tool_id) or TOOL_RUNNERS.get(definition.tool_id)
    if runner is None:
        return refused("provider_unavailable", entry.id, entry.name)
    return await _call(identity, entry, definition, args, chosen, runner, call_id)


@dataclass(frozen=True)
class _Source:
    entry: AppDefinition
    account: store.Connection
    credential: str = field(repr=False)


async def _source(identity: Identity, wanted: Source) -> _Source | Refused:
    """The account a read of that app would use now. It is not on the approval card. The files are, each by its id, which is one file whichever account
    opens it."""
    entry = registry.app(wanted.app)
    if entry is None:
        return refused("not_connected", wanted.app, wanted.app)
    account = await accounts.choose(identity, entry)
    if isinstance(account, Refused):
        return account
    if wanted.needs_scopes - set(account.granted_scopes):
        return refused("missing_scope", entry.id, entry.name)
    try:
        return _Source(entry, account, await tokens.credential(identity.tenant, account, entry))
    except tokens.NeedsReconnectError:
        return refused("needs_reconnect", entry.id, entry.name)
    except oauth.ProviderError:
        return refused("provider_unavailable", entry.id, entry.name)


async def _source_refused(identity: Identity, source: _Source, cause: oauth.ProviderError) -> Refused:
    if cause.status == 401:
        await tokens.needs_reconnect(identity.tenant, source.account, "HTTP 401")
        return refused("needs_reconnect", source.entry.id, source.entry.name)
    return refused("provider_refused" if cause.failure == "refused" else "provider_unavailable", source.entry.id, source.entry.name)


async def _call(identity: Identity, entry: AppDefinition, definition: ToolDefinition, args: BaseModel, chosen: store.Connection, runner: ToolRunner,
                call_id: str) -> str | Refused:
    result = await _attempt(identity, entry, definition, args, chosen, runner, call_id)
    # A token nobody gave an end to was refused: it may only have run out. A 401 did nothing, and a tool's one write is its last call, so it is safe to repeat
    # (what a carrying tool uploaded before it is unpublished, and Facebook deletes it).
    if isinstance(result, _TokenRefused) and tokens.can_renew(entry, chosen):
        result = await _attempt(identity, entry, definition, args, chosen, runner, call_id, refused_token=result.token)
    if isinstance(result, _TokenRefused):  # still fresh by its clock, or just renewed: the person took the access back at the provider
        await tokens.needs_reconnect(identity.tenant, chosen, "HTTP 401")
        return refused("needs_reconnect", entry.id, entry.name)
    return result


@dataclass(frozen=True)
class _TokenRefused:
    token: str = field(repr=False)


async def _attempt(identity: Identity, entry: AppDefinition, definition: ToolDefinition, args: BaseModel, chosen: store.Connection, runner: ToolRunner,
                   call_id: str, refused_token: str | None = None) -> str | Refused | _TokenRefused:
    try:
        credential = await tokens.credential(identity.tenant, chosen, entry, refused=refused_token)
    except tokens.NeedsReconnectError:
        return refused("needs_reconnect", entry.id, entry.name)
    except oauth.ProviderError:  # the refresh went unanswered: nothing reached the tool's endpoint
        return refused("provider_unavailable", entry.id, entry.name)
    settings = host.settings()
    started = time.monotonic()
    try:
        text = await runner(credential, args, host.transport(), settings.connected_apps_timeout_seconds,
                            call_key(identity.tenant, chosen.id, call_id))
    except oauth.ProviderError as exc:
        if exc.status == 401:
            return _TokenRefused(credential)
        if exc.status == 404:
            return refused("provider_refused", entry.id, entry.name, "{app} has nothing with that id, or this account cannot see it.")
        return refused("provider_refused" if exc.failure == "refused" else "provider_unavailable", entry.id, entry.name)
    except httpx.HTTPError as exc:
        if definition.tier == "read_only":
            return refused("provider_unavailable", entry.id, entry.name)
        raise OutcomeUnknownError(f"{entry.name} did not confirm the request ({type(exc).__name__})") from None
    finally:
        TOOL_SECONDS.record(time.monotonic() - started, {"app": entry.id})
    await _touch(identity, chosen)
    return _bound(scrub(text), settings.connected_apps_result_max_chars)


async def _touch(identity: Identity, used: store.Connection) -> None:
    async with host.connection() as conn:
        await store.touch(conn, tenant=identity.tenant, connection_id=used.id)


def _bound(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[cut: {len(text) - limit} more characters not shown]"
