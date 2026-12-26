"""One tool call through a connected account (specs/038 US3): the account checked again, the credential, the provider, then scrub and bound.

The host recorded which account a person saw when it approved a write; `run` chooses again and refuses `account_changed` when the choice moved,
so an approval never runs on an account nobody looked at. Only a provider's *answer* becomes a refusal (`ProviderError`): a timeout or a broken
connection propagates, because a write that timed out may have reached the provider and "nothing was done" would be a lie (the host surfaces it
as a write that may have run, pattern 61). The text is scrubbed before it is cut, so a cut can never leave half a token unscrubbed.
"""
import time
from collections.abc import Awaitable, Callable

import httpx
from pydantic import BaseModel

from connected_apps import accounts, host, store, tokens
from connected_apps.catalog import AppDefinition, ToolDefinition, registry
from connected_apps.host import Identity
from connected_apps.metrics import TOOL_CALLS, TOOL_SECONDS
from connected_apps.providers import oauth
from connected_apps.refusals import Refused, refused
from connected_apps.scrub import scrub

# (credential, args, transport, timeout) -> the provider's answer as text. Raises oauth.ProviderError when the provider answered with a failure.
ToolRunner = Callable[[str, BaseModel, httpx.AsyncBaseTransport | None, float], Awaitable[str]]

# Filled by each provider's module, keyed by Tool ID. A catalog tool with no runner yet is `provider_unavailable`, never a crash.
TOOL_RUNNERS: dict[str, ToolRunner] = {}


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


async def run(identity: Identity, tool_id: str, args: BaseModel, *, connection_id: str) -> str | Refused:
    entry, definition = lookup(tool_id)
    outcome = "refused"
    try:
        result = await _run(identity, entry, definition, args, connection_id)
        if isinstance(result, str):
            outcome = "ok"
        elif result.kind in ("provider_unavailable", "provider_refused"):
            outcome = "provider_error"
        return result
    finally:
        TOOL_CALLS.add(1, {"app": entry.id, "tier": definition.tier, "outcome": outcome})


async def _run(identity: Identity, entry: AppDefinition, definition: ToolDefinition, args: BaseModel, connection_id: str) -> str | Refused:
    chosen = await accounts.choose(identity, entry)
    if isinstance(chosen, Refused):
        return chosen
    if chosen.id != connection_id:
        return refused("account_changed", entry.id, entry.name)
    if definition.needs_scopes - set(chosen.granted_scopes):
        return refused("missing_scope", entry.id, entry.name)
    runner = TOOL_RUNNERS.get(definition.tool_id)
    if runner is None:
        return refused("provider_unavailable", entry.id, entry.name)
    try:
        credential = await tokens.credential(identity.tenant, chosen, entry)
    except tokens.NeedsReconnectError:
        return refused("needs_reconnect", entry.id, entry.name)
    except oauth.ProviderError:  # the refresh went unanswered: nothing reached the tool's endpoint
        return refused("provider_unavailable", entry.id, entry.name)
    settings = host.settings()
    started = time.monotonic()
    try:
        text = await runner(credential, args, host.transport(), settings.connected_apps_timeout_seconds)
    except oauth.ProviderError as exc:
        return refused("provider_refused" if exc.failure == "refused" else "provider_unavailable", entry.id, entry.name)
    finally:
        TOOL_SECONDS.record(time.monotonic() - started, {"app": entry.id})
    async with host.connection() as conn:
        await store.touch(conn, tenant=identity.tenant, connection_id=chosen.id)
    return _bound(scrub(text), settings.connected_apps_result_max_chars)


def _bound(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[cut: {len(text) - limit} more characters not shown]"
