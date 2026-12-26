"""Which account a call uses: chosen by code, never by the model (specs/038 research.md R4).

The person's own connection of that app marked *in use*; else the team's marked *in use*; else none. A run with no person behind it (a system
run) looks at the team's only. A chosen connection that needs reconnecting is still the chosen one: the call says so rather than quietly using the
team's account instead of the person's.
"""
from connected_apps import host, store
from connected_apps.catalog import AppDefinition
from connected_apps.host import Identity
from connected_apps.refusals import Refused, refused


async def choose(identity: Identity, entry: AppDefinition) -> store.Connection | Refused:
    async with host.connection() as conn:
        visible = [c for c in await store.list_visible(conn, tenant=identity.tenant, principal=identity.principal) if c.app == entry.id and c.in_use]
    mine = None if identity.system_run else next((c for c in visible if c.scope == "personal" and c.owner == identity.principal), None)
    chosen = mine or next((c for c in visible if c.scope == "team"), None)
    if chosen is None:
        return refused("not_connected", entry.id, entry.name)
    if chosen.status == "needs_reconnect":
        return refused("needs_reconnect", entry.id, entry.name)
    return chosen
