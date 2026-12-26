"""The `ConnectedApps` port (`app/ports/outbound/connected_apps.py`) over the connected apps package: its catalog as `ToolSpec`s, its account
choice as an `AccountRef`, its calls with the result framed as untrusted data (a provider's text is a third party's, like a fetched page).

Being a submodule of `app.connections_integration`, importing this runs the package's wiring first.
"""
from collections.abc import Sequence

from pydantic import BaseModel

from app.connections_integration.http import identity
from app.core.security import SecurityCtx
from app.core.untrusted import frame_untrusted
from app.ports.outbound.connected_apps import AccountRef, Refusal, ToolSpec
from connected_apps import host, runner, store
from connected_apps.catalog import registry
from connected_apps.refusals import Refused


def _refusal(found: Refused) -> Refusal:
    return Refusal(kind=found.kind, app=found.app, app_name=found.app_name, message=found.message)


def _account(connection: store.Connection) -> AccountRef:
    return AccountRef(connection_id=connection.id, app=connection.app, scope=connection.scope, owner=connection.owner, display_name=connection.name)


class PackageConnectedApps:
    def tool_specs(self, apps: Sequence[str]) -> list[ToolSpec]:
        settings, wanted = host.settings(), set(apps)
        return [
            ToolSpec(tool_id=tool.tool_id, name=tool.tool_id.lower(), app=entry.id, app_name=entry.name, title=tool.title,
                     description=tool.description, tier=tool.tier, args_model=tool.args, describe=tool.describe)
            for entry in registry.all_apps()
            if entry.id in wanted and registry.is_configured(entry, settings)
            for tool in entry.tools
        ]

    async def account_for(self, ctx: SecurityCtx, app: str) -> AccountRef | Refusal:
        found = await runner.account_for(identity(ctx), app)
        return _refusal(found) if isinstance(found, Refused) else _account(found)

    async def run(self, ctx: SecurityCtx, tool_id: str, args: BaseModel, *, account: AccountRef) -> str | Refusal:
        result = await runner.run(identity(ctx), tool_id, args, connection_id=account.connection_id)
        return _refusal(result) if isinstance(result, Refused) else frame_untrusted(result)
