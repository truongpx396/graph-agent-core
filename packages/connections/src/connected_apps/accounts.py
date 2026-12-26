"""Which account a call uses: chosen by code, never by the model (specs/038 research.md R4).

The person's own connection of that app marked *in use*; else the team's marked *in use*; else none. A run with no person behind it (a system
run) looks at the team's only. A chosen connection that needs reconnecting is still the chosen one: the call says so rather than quietly using the
team's account instead of the person's.
"""
from connected_apps import host, store
from connected_apps.catalog import AppDefinition
from connected_apps.host import Identity
from connected_apps.refusals import Refused, refused


async def _in_use(identity: Identity, entry: AppDefinition) -> list[store.Connection]:
    """The accounts in use this caller may act through, at most two, their own first."""
    async with host.connection() as conn:
        visible = [c for c in await store.list_visible(conn, tenant=identity.tenant, principal=identity.principal) if c.app == entry.id and c.in_use]
    mine = [] if identity.system_run else [c for c in visible if c.scope == "personal" and c.owner == identity.principal]
    return mine + [c for c in visible if c.scope == "team"]


async def choose(identity: Identity, entry: AppDefinition) -> store.Connection | Refused:
    return _usable(next(iter(await _in_use(identity, entry)), None), entry)


async def recorded(identity: Identity, entry: AppDefinition, connection_id: str) -> store.Connection | Refused:
    """The account a person was shown when they approved, if it is still in use and this caller may act through it. Not the caller's own first
    choice: whoever approves a call on the TEAM's account may have a personal one too, and theirs is not what the card named."""
    found = await _in_use(identity, entry)
    if found and all(c.id != connection_id for c in found):
        return refused("account_changed", entry.id, entry.name)
    return _usable(next((c for c in found if c.id == connection_id), None), entry)


def _usable(chosen: store.Connection | None, entry: AppDefinition) -> store.Connection | Refused:
    if chosen is None:
        return refused("not_connected", entry.id, entry.name)
    if chosen.status == "needs_reconnect":
        return refused("needs_reconnect", entry.id, entry.name)
    return chosen
