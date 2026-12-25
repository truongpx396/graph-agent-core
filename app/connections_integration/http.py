"""The connected apps package's HTTP handlers as the app's routes call them (specs/038 research.md R11): the verified `SecurityCtx` becomes the
package's `Identity`, and nothing else of the request reaches the package.

Who may manage the team's accounts is the same answer as who may change the tenant's connectors: the people `CONNECTORS_ADMINS` names, or
every staff member while it is empty (this app has no role model; docs/CHANNEL_PATTERNS.md 137).

Being a submodule of `app.connections_integration`, importing this runs the package's wiring first.
"""
from app.core.config import CONNECTORS_ADMINS
from app.core.security import SecurityCtx
from connected_apps import http as package_http
from connected_apps.host import Identity

AppNotOfferedError = package_http.AppNotOfferedError
AppList = package_http.AppList
AppDetail = package_http.AppDetail
Tab = package_http.Tab
QUERY_MAX = package_http.QUERY_MAX


def identity(ctx: SecurityCtx) -> Identity:
    return Identity(tenant=ctx["tenant"], principal=ctx["principal"], can_manage_team=not CONNECTORS_ADMINS or ctx["principal"] in CONNECTORS_ADMINS)


async def list_apps(ctx: SecurityCtx, *, q: str | None, category: str | None, tab: Tab) -> AppList:
    return await package_http.list_apps(identity(ctx), q=q, category=category, tab=tab)


async def app_detail(ctx: SecurityCtx, app_id: str) -> AppDetail:
    return await package_http.app_detail(identity(ctx), app_id)


def logo(app_id: str) -> bytes:
    return package_http.logo(app_id)
