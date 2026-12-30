"""The `ConnectedApps` port (`app/ports/outbound/connected_apps.py`) over the connected apps package: its catalog as `ToolSpec`s, its account
choice as an `AccountRef`, its calls with the result framed as untrusted data (a provider's text is a third party's, like a fetched page).

Being a submodule of `app.connections_integration`, importing this runs the package's wiring first.
"""
from collections.abc import Sequence
from functools import partial

from pydantic import BaseModel

from app.connections_integration.http import identity
from app.core.security import SecurityCtx
from app.core.untrusted import frame_untrusted
from app.ports.outbound.connected_apps import AccountRef, Refusal, ToolSpec
from connected_apps import host, runner, store
from connected_apps.catalog import registry, steps
from connected_apps.refusals import Refused


def _refusal(found: Refused) -> Refusal:
    return Refusal(kind=found.kind, app=found.app, app_name=found.app_name, message=found.message)


def _account(connection: store.Connection) -> AccountRef:
    return AccountRef(connection_id=connection.id, app=connection.app, scope=connection.scope, owner=connection.owner, display_name=connection.full_name)


class PackageConnectedApps:
    def __init__(self, *, every_app: bool = False) -> None:
        """`every_app` offers the apps nobody configured here too: for a check of what the model is told, which must not depend on this machine's `.env`.
        Such a tool still answers "not connected"."""
        self._every_app = every_app

    def tool_specs(self, apps: Sequence[str]) -> list[ToolSpec]:
        settings, wanted = host.settings(), set(apps)
        return [
            ToolSpec(tool_id=tool.tool_id, name=tool.tool_id.lower(), app=entry.id, app_name=entry.name, title=tool.title,
                     description=tool.description, tier=tool.tier, args_model=tool.args, describe=tool.describe,
                     rows=tool.rows, subject=partial(steps.about, entry, tool), summarize=partial(steps.found, tool),
                     timeout_seconds=tool.timeout_seconds)
            for entry in registry.all_apps()
            if entry.id in wanted
            for tool in (entry.tools if self._every_app else registry.offered_tools(entry, settings))
        ]

    async def account_for(self, ctx: SecurityCtx, app: str) -> AccountRef | Refusal:
        found = await runner.account_for(identity(ctx), app)
        return _refusal(found) if isinstance(found, Refused) else _account(found)

    async def run(self, ctx: SecurityCtx, tool_id: str, args: BaseModel, *, account: AccountRef, call_id: str) -> str | Refusal:
        result = await runner.run(identity(ctx), tool_id, args, connection_id=account.connection_id, call_id=call_id)
        return _refusal(result) if isinstance(result, Refused) else frame_untrusted(result)
