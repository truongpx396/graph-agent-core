"""The apps this package knows, and which of them a deployment offers.

Each provider's pull request adds its apps to `_APPS`, in the order the Apps page shows them. `tests/test_catalog_rules.py` runs `catalog_problems` over
whatever is here, so an app cannot be added that breaks a rule.
"""
from connected_apps.catalog.facebook import FACEBOOK
from connected_apps.catalog.gmail import GMAIL
from connected_apps.catalog.googlecalendar import GOOGLE_CALENDAR
from connected_apps.catalog.googledocs import GOOGLE_DOCS
from connected_apps.catalog.googledrive import GOOGLE_DRIVE
from connected_apps.catalog.googlesheets import GOOGLE_SHEETS
from connected_apps.catalog.notion import NOTION
from connected_apps.catalog.slack import SLACK
from connected_apps.catalog.slackbot import SLACKBOT
from connected_apps.catalog.telegram import TELEGRAM
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition
from connected_apps.settings import ConnectedAppsSettings

_APPS: tuple[AppDefinition, ...] = (GMAIL, GOOGLE_CALENDAR, GOOGLE_DRIVE, GOOGLE_SHEETS, GOOGLE_DOCS, NOTION, SLACK, SLACKBOT, TELEGRAM, FACEBOOK)


def all_apps() -> tuple[AppDefinition, ...]:
    return _APPS


def app(app_id: str) -> AppDefinition | None:
    return next((candidate for candidate in _APPS if candidate.id == app_id), None)


def tool(tool_id: str) -> ToolDefinition | None:
    return next((candidate for entry in _APPS for candidate in entry.tools if candidate.tool_id == tool_id), None)


def enabled_apps(settings: ConnectedAppsSettings) -> tuple[AppDefinition, ...]:
    """The apps the deployment lists, in catalog order. An id the catalog does not know is skipped."""
    wanted = set(settings.enabled_app_ids)
    return tuple(entry for entry in _APPS if entry.id in wanted)


def is_configured(entry: AppDefinition, settings: ConnectedAppsSettings) -> bool:
    """Listed, sealing keys set, and (for an OAuth app) its provider's client set and a public URL to come back to. An app that is enabled
    but not configured is shown greyed out with the reason; it is never offered to the agent."""
    if entry.id not in settings.enabled_app_ids or not settings.keys:
        return False
    if isinstance(entry.method, OAuth2Method):
        return settings.client_for(entry.method.provider) is not None and bool(settings.redirect_uri)
    return True


def offered_tools(entry: AppDefinition, settings: ConnectedAppsSettings) -> tuple[ToolDefinition, ...]:
    """What the agent gets of a configured app: a tool that reads from an app nobody can connect here could only ever refuse."""
    def reachable(definition: ToolDefinition) -> bool:
        source = app(definition.source.app) if definition.source else None
        return definition.source is None or (source is not None and is_configured(source, settings))

    return tuple(definition for definition in entry.tools if is_configured(entry, settings) and reachable(definition))
