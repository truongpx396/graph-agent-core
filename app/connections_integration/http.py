"""The connected apps package's HTTP handlers as the app's routes call them (specs/038 research.md R11): the verified `SecurityCtx` becomes the
package's `Identity`, and nothing else of the request reaches the package.

Who may manage the team's accounts is the same answer as who may change the tenant's connectors: the people `CONNECTORS_ADMINS` names, or
every staff member while it is empty (this app has no role model; docs/CHANNEL_PATTERNS.md 137).

Being a submodule of `app.connections_integration`, importing this runs the package's wiring first.
"""
from typing import Literal

from app.core.config import CONNECTORS_ADMINS, settings
from app.core.security import SecurityCtx, roles_of
from app.core.system_runs import StartRules
from connected_apps import flows, manage
from connected_apps import http as package_http
from connected_apps.host import Identity

AppNotOfferedError = package_http.AppNotOfferedError
AppList = package_http.AppList
AppDetail = package_http.AppDetail
Tab = package_http.Tab
QUERY_MAX = package_http.QUERY_MAX
Account = package_http.Account
Scope = Literal["personal", "team"]
Started = flows.Started
Completed = flows.Completed
ConnectRefusedError = flows.ConnectRefusedError
AccountNotFoundError = manage.AccountNotFoundError
Disconnected = manage.Disconnected
KEEP_NAME = manage.KEEP_NAME
COOKIE_NAME = flows.COOKIE_NAME
COOKIE_PATH = flows.COOKIE_PATH


def identity(ctx: SecurityCtx) -> Identity:
    """Also what the agent's adapter uses. A system run is the service account whose verified token carries a role the operator named for
    system runs (app/core/system_runs.py): it may use only the team's accounts, and connect none."""
    system_run = bool(roles_of(ctx) & StartRules.from_settings(settings).roles)
    return Identity(tenant=ctx["tenant"], principal=ctx["principal"], system_run=system_run,
                    can_manage_team=not system_run and (not CONNECTORS_ADMINS or ctx["principal"] in CONNECTORS_ADMINS))


async def list_apps(ctx: SecurityCtx, *, q: str | None, category: str | None, tab: Tab) -> AppList:
    return await package_http.list_apps(identity(ctx), q=q, category=category, tab=tab)


async def app_detail(ctx: SecurityCtx, app_id: str) -> AppDetail:
    return await package_http.app_detail(identity(ctx), app_id)


async def start_connect(ctx: SecurityCtx, app_id: str, *, scope: Scope, return_to: str) -> Started:
    return await flows.start_connect(identity(ctx), app_id, scope, return_to)


async def connect_secret(ctx: SecurityCtx, app_id: str, *, scope: Scope, secret: str) -> Account:
    connection = await flows.connect_secret(identity(ctx), app_id, scope, secret)
    return package_http.account_view(connection)


async def start_reconnect(ctx: SecurityCtx, connection_id: str, *, return_to: str) -> Started:
    return await flows.start_reconnect(identity(ctx), connection_id, return_to)


async def change_account(ctx: SecurityCtx, connection_id: str, *, label: str | manage.KeepName | None, choose: bool) -> Account:
    return package_http.account_view(await manage.change(identity(ctx), connection_id, label=label, choose=choose))


async def disconnect(ctx: SecurityCtx, connection_id: str) -> Disconnected:
    return await manage.disconnect(identity(ctx), connection_id)


async def complete_connect(query: dict[str, str], cookie: str | None) -> Completed:
    """The provider's redirect back: no identity here, the flow record says whose it is (connected_apps/flows.py)."""
    return await flows.complete_connect(query, cookie)


async def choices(ctx: SecurityCtx, app_id: str, key: str) -> tuple[tuple[str, str], ...]:
    return await flows.choices(identity(ctx), app_id, key)


async def choose(ctx: SecurityCtx, app_id: str, key: str, account_id: str) -> Account:
    return package_http.account_view(await flows.choose(identity(ctx), app_id, key, account_id))


def logo(app_id: str) -> bytes:
    return package_http.logo(app_id)
