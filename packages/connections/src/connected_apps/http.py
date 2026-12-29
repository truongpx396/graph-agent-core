"""What a host's routes answer (specs/038 contracts/http-api.md), as plain async functions returning dataclasses (research.md R11).

No web framework here: the agent app maps these onto FastAPI routes (`app/adapters/inbound/api/routers/apps.py`); another host maps them onto
its own. The caller passes the `Identity` it verified; nothing here reads one from a request.

Delivery PR 2 has the reading half: the catalog with counts and filters, an app's page (its accounts and its tools) and its logo.

**The counts are facets.** The search applies to everything. The tab counts are taken after the category filter, the category counts after
the tab filter, and the list after both, so each number says what clicking it would show.
"""
import re
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from typing import Any, Literal

from pydantic import BaseModel

from connected_apps import host, store
from connected_apps.catalog import (
    CATEGORIES,
    AppDefinition,
    OAuth2Method,
    ToolDefinition,
    enabled_apps,
    is_configured,
)
from connected_apps.host import Identity
from connected_apps.settings import ConnectedAppsSettings

Tab = Literal["all", "connected", "shared"]
QUERY_MAX = 100
_APP_ID = re.compile(r"^[a-z][a-z0-9]{0,31}$")
_LOGOS = "assets/logos"


class AppNotOfferedError(LookupError):
    """The app is not in this deployment's catalog (unknown, or not in CONNECTED_APPS_ENABLED). A host answers 404."""


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    count: int


@dataclass(frozen=True)
class AppSummary:
    id: str
    name: str
    category: str
    logo_url: str
    tool_count: int
    configured: bool
    active_connections: int
    scopes_allowed: tuple[str, ...]


@dataclass(frozen=True)
class AppList:
    counts: dict[str, int]
    categories: tuple[Category, ...]
    apps: tuple[AppSummary, ...]


@dataclass(frozen=True)
class Argument:
    name: str
    type: str  # string, integer, boolean, email, array<email>, one of: a | b
    required: bool
    description: str


@dataclass(frozen=True)
class ToolView:
    tool_id: str
    title: str
    description: str
    tier: str
    asks_first: bool  # every write waits for a person's approval (constitution Principle II)
    arguments: tuple[Argument, ...]


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    account: str  # the provider's own name for it, which a rename does not change
    label: str | None
    status: str
    in_use: bool
    connected_at: datetime
    last_used_at: datetime | None
    missing_scopes: tuple[str, ...]
    blocked_tools: tuple[str, ...]  # the titles of the tools that need one of them


@dataclass(frozen=True)
class AppDetail:
    id: str
    name: str
    category: str
    description: str
    logo_url: str
    configured: bool
    method: Literal["oauth2", "secret"]
    secret_label: str | None  # a secret app's field ("Bot token") and where to get one, for the connect dialog
    secret_help: str | None
    scopes_allowed: tuple[str, ...]
    can_manage_team: bool
    yours: tuple[Account, ...]
    team: tuple[Account, ...]
    tools: tuple[ToolView, ...]


def category_id(name: str) -> str:
    """'Content & Files' -> 'content-and-files'."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("&", "and")).strip("-")


def logo_url(app_id: str) -> str:
    return f"/v1/apps/{app_id}/logo"


async def _visible(identity: Identity) -> list[store.Connection]:
    async with host.connection() as conn:
        return await store.list_visible(conn, tenant=identity.tenant, principal=identity.principal)


def _matches(entry: AppDefinition, query: str) -> bool:
    needle = query.casefold()
    return needle in entry.name.casefold() or needle in entry.id or needle in entry.description.casefold()


async def list_apps(identity: Identity, *, q: str | None = None, category: str | None = None, tab: Tab = "all") -> AppList:
    settings = host.settings()
    query = (q or "").strip()[:QUERY_MAX]
    offered = [entry for entry in enabled_apps(settings) if not query or _matches(entry, query)]
    connections = await _visible(identity)
    by_app: dict[str, list[store.Connection]] = {}
    for connection in connections:
        by_app.setdefault(connection.app, []).append(connection)

    def in_tab(entry: AppDefinition, which: Tab) -> bool:
        if which == "connected":
            return bool(by_app.get(entry.id))
        if which == "shared":
            return any(c.scope == "team" for c in by_app.get(entry.id, ()))
        return True

    def in_category(entry: AppDefinition) -> bool:
        return category is None or category_id(entry.category) == category

    counts = {which: sum(1 for entry in offered if in_category(entry) and in_tab(entry, which)) for which in ("all", "connected", "shared")}
    in_this_tab = [entry for entry in offered if in_tab(entry, tab)]
    categories = tuple(
        Category(id=category_id(name), name=name, count=count)
        for name in CATEGORIES
        if (count := sum(1 for entry in in_this_tab if entry.category == name))
    )
    apps = tuple(
        AppSummary(
            id=entry.id, name=entry.name, category=category_id(entry.category), logo_url=logo_url(entry.id), tool_count=len(entry.tools),
            configured=is_configured(entry, settings),
            active_connections=sum(1 for c in by_app.get(entry.id, ()) if c.status == "active"),
            scopes_allowed=tuple(sorted(entry.scopes_allowed)),
        )
        for entry in in_this_tab
        if in_category(entry)
    )
    return AppList(counts=counts, categories=categories, apps=apps)


def offered_app(app_id: str, settings: ConnectedAppsSettings) -> AppDefinition:
    entry = next((candidate for candidate in enabled_apps(settings) if candidate.id == app_id), None)
    if entry is None:
        raise AppNotOfferedError(app_id)
    return entry


def _account(connection: store.Connection, entry: AppDefinition) -> Account:
    asked = entry.method.scopes if isinstance(entry.method, OAuth2Method) else ()
    return Account(
        id=connection.id, name=connection.name, account=connection.display_name, label=connection.label, status=connection.status, in_use=connection.in_use,
        connected_at=connection.created_at, last_used_at=connection.last_used_at,
        missing_scopes=tuple(scope for scope in asked if scope not in connection.granted_scopes),
        blocked_tools=tuple(tool.title for tool in entry.tools if tool.needs_scopes - set(connection.granted_scopes)),
    )


def account_view(connection: store.Connection) -> Account:
    """A stored connection as the app page lists it (a newly connected one, for the host to return)."""
    return _account(connection, offered_app(connection.app, host.settings()))


async def app_detail(identity: Identity, app_id: str) -> AppDetail:
    settings = host.settings()
    entry = offered_app(app_id, settings)
    mine = [c for c in await _visible(identity) if c.app == entry.id]
    return AppDetail(
        id=entry.id, name=entry.name, category=category_id(entry.category), description=entry.description, logo_url=logo_url(entry.id),
        configured=is_configured(entry, settings), method="oauth2" if isinstance(entry.method, OAuth2Method) else "secret",
        secret_label=None if isinstance(entry.method, OAuth2Method) else entry.method.field_label,
        secret_help=None if isinstance(entry.method, OAuth2Method) else entry.method.help,
        scopes_allowed=tuple(sorted(entry.scopes_allowed)), can_manage_team=identity.can_manage_team,
        yours=tuple(_account(c, entry) for c in mine if c.scope == "personal"),
        team=tuple(_account(c, entry) for c in mine if c.scope == "team"),
        tools=tuple(tool_view(definition) for definition in entry.tools),
    )


def tool_view(definition: ToolDefinition) -> ToolView:
    return ToolView(
        tool_id=definition.tool_id, title=definition.title, description=definition.description, tier=definition.tier,
        asks_first=definition.tier != "read_only", arguments=arguments(definition.args),
    )


def _type_of(schema: dict[str, Any], definitions: dict[str, Any]) -> str:
    if "$ref" in schema:
        schema = definitions.get(schema["$ref"].rsplit("/", 1)[-1], {})
    options = [option for option in schema.get("anyOf", ()) if option.get("type") != "null"]
    if options:
        return _type_of(options[0], definitions)
    if "enum" in schema:
        return "one of: " + " | ".join(str(value) for value in schema["enum"])
    if "const" in schema:
        return f"one of: {schema['const']}"
    if schema.get("type") == "array":
        return f"array<{_type_of(schema.get('items', {}), definitions)}>"
    if schema.get("format") in ("email", "date-time", "date", "uri"):
        return str(schema["format"])
    return str(schema.get("type", "object"))


def _nullable(schema: dict[str, Any]) -> bool:
    return any(option.get("type") == "null" for option in schema.get("anyOf", ()))


def arguments(model: type[BaseModel]) -> tuple[Argument, ...]:
    """The tool's arguments as the Apps page lists them, from the same model the agent's tool schema is built from."""
    schema = model.model_json_schema()
    required = set(schema.get("required", ()))
    definitions = schema.get("$defs", {})
    return tuple(
        Argument(name=name, type=_type_of(prop, definitions), required=name in required and not _nullable(prop), description=str(prop.get("description", "")))
        for name, prop in schema.get("properties", {}).items()
    )


def logo(app_id: str) -> bytes:
    """The app's SVG from the package's assets, or a lettermark when it has none yet (each provider's pull request adds its file). Public: it
    carries no personal data, and an `<img>` cannot send a token. An id that is not shaped like one gets the lettermark too, never a file read."""
    if _APP_ID.match(app_id):
        asset = resources.files("connected_apps").joinpath(_LOGOS, f"{app_id}.svg")
        if asset.is_file():
            return asset.read_bytes()
    return lettermark(app_id)


def lettermark(app_id: str) -> bytes:
    """A rounded square with the id's first letter. Built from one character of [a-z0-9] or '?', so nothing a caller sends reaches the markup.
    Mid greys, not `currentColor`: an SVG in an `<img>` does not inherit the page's colour, so one fixed tone has to read on light and dark."""
    letter = app_id[:1].upper() if app_id[:1].isascii() and app_id[:1].isalnum() else "?"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" role="img" aria-label="' + letter + '">'
        '<rect width="48" height="48" rx="10" fill="#8a8f98" opacity="0.22"/>'
        '<text x="24" y="31" text-anchor="middle" font-family="system-ui, sans-serif" font-size="22" font-weight="600" fill="#6b7280">'
        + letter + "</text></svg>"
    ).encode("ascii")
