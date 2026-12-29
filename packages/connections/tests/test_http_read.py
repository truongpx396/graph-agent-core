"""The reading half of the HTTP contract (contracts/http-api.md, "Reading"), over a test-only catalog and a fake store."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal

import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, StringConstraints

import connected_apps
from connected_apps import host, http, store
from connected_apps.catalog import (
    AppDefinition,
    OAuth2Method,
    SecretMethod,
    ToolDefinition,
    registry,
)
from connected_apps.host import Identity
from connected_apps.settings import ConnectedAppsSettings

NOW = datetime(2026, 12, 26, tzinfo=UTC)
ME = Identity(tenant="t1", principal="lan", can_manage_team=False)


class Search(BaseModel):
    query: str = Field(max_length=500, description="Gmail search syntax.")
    max_results: int = Field(default=10, ge=1, le=25)


class Send(BaseModel):
    to: list[Annotated[str, StringConstraints(max_length=320)]] = Field(max_length=20, json_schema_extra={"format": "email"})
    kind: Literal["plain", "html"] = "plain"
    reply_to: str | None = Field(default=None, max_length=200)


MAIL = AppDefinition(
    id="mail", name="Mail", category="Communication", description="Read and send email.", logo="mail.svg", tool_prefix="MAIL_",
    method=OAuth2Method(provider="google", scopes=("mail.read", "mail.send")), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition("MAIL_SEARCH", "Search emails", "Search the mailbox.", "read_only", Search, frozenset({"mail.read"})),
        ToolDefinition("MAIL_SEND", "Send an email", "Send one.", "outward", Send, frozenset({"mail.send"}), lambda a, n: "Send", "natural"),
    ),
)
DOCS = AppDefinition(
    id="docs", name="Docs", category="Content & Files", description="Documents.", logo="docs.svg", tool_prefix="DOCS_",
    method=OAuth2Method(provider="google", scopes=("docs",)), scopes_allowed=frozenset({"personal", "team"}), tools=(),
)
BOT = AppDefinition(
    id="bot", name="Bot", category="Communication", description="A chat bot.", logo="bot.svg", tool_prefix="BOT_",
    method=SecretMethod(field_label="Bot token", help="From the bot's maker."), scopes_allowed=frozenset({"team"}), tools=(),
)
HIDDEN = AppDefinition(
    id="hidden", name="Hidden", category="Social", description="Not offered here.", logo="h.svg", tool_prefix="HIDDEN_",
    method=SecretMethod(field_label="Token", help=""), scopes_allowed=frozenset({"personal"}), tools=(),
)


def connection(app: str, *, owner: str | None = "lan", status: str = "active", granted=("mail.read",), label=None) -> store.Connection:
    return store.Connection(
        id=str(uuid.uuid4()), tenant="t1", app=app, scope="personal" if owner else "team", owner=owner, provider_account_id="acct",
        display_name=f"{app}@example.com", label=label, granted_scopes=tuple(granted), status=status, in_use=True, access_expires_at=None,
        created_by=owner or "admin", created_at=NOW, updated_at=NOW, last_used_at=None,
    )


class _Source:
    @asynccontextmanager
    async def _connection(self):
        yield "conn"

    def connection(self):
        return self._connection()


class _Flows:
    async def put(self, key, value, ttl_seconds):
        return None

    async def peek(self, key):
        return None

    async def take(self, key):
        return None


@pytest.fixture
def visible(monkeypatch):
    """The connections the store returns for the caller; the test fills it."""
    rows: list[store.Connection] = []
    seen: list[dict] = []

    async def list_visible(conn, *, tenant, principal):
        seen.append({"tenant": tenant, "principal": principal})
        return list(rows)

    monkeypatch.setattr(registry, "_APPS", (MAIL, DOCS, BOT, HIDDEN))
    monkeypatch.setattr(store, "list_visible", list_visible)
    settings = ConnectedAppsSettings(
        _env_file=None, connected_apps_enabled="mail,docs,bot", connected_apps_keys=Fernet.generate_key().decode(),
        connected_apps_public_url="https://api.example.com", google_oauth_client_id="id", google_oauth_client_secret="s",
    )
    connected_apps.configure(source=_Source(), flows=_Flows(), settings=settings)
    yield rows, seen
    host.unconfigure()


async def test_only_the_apps_the_deployment_offers_are_listed(visible):
    listed = await http.list_apps(ME)

    assert [app.id for app in listed.apps] == ["mail", "docs", "bot"]
    assert listed.counts == {"all": 3, "connected": 0, "shared": 0}
    assert [(c.id, c.name, c.count) for c in listed.categories] == [("communication", "Communication", 2), ("content-and-files", "Content & Files", 1)]
    mail = listed.apps[0]
    assert (mail.logo_url, mail.tool_count, mail.configured, mail.scopes_allowed) == ("/v1/apps/mail/logo", 2, True, ("personal", "team"))


async def test_the_store_is_asked_for_this_tenant_and_this_person(visible):
    _, seen = visible

    await http.list_apps(ME)

    assert seen == [{"tenant": "t1", "principal": "lan"}]


async def test_an_enabled_app_missing_its_client_is_listed_as_not_configured(visible):
    host.configure(source=_Source(), flows=_Flows(), settings=ConnectedAppsSettings(
        _env_file=None, connected_apps_enabled="mail,bot", connected_apps_keys=Fernet.generate_key().decode(),
    ))

    listed = await http.list_apps(ME)

    assert {app.id: app.configured for app in listed.apps} == {"mail": False, "bot": True}


async def test_connected_counts_mine_and_the_teams_and_shared_counts_the_teams(visible):
    rows, _ = visible
    rows += [connection("mail"), connection("mail", status="needs_reconnect"), connection("bot", owner=None)]

    listed = await http.list_apps(ME)

    assert listed.counts == {"all": 3, "connected": 2, "shared": 1}
    assert {app.id: app.active_connections for app in listed.apps} == {"mail": 1, "docs": 0, "bot": 1}
    assert [app.id for app in (await http.list_apps(ME, tab="connected")).apps] == ["mail", "bot"]
    assert [app.id for app in (await http.list_apps(ME, tab="shared")).apps] == ["bot"]


async def test_the_counts_are_facets_of_the_search_the_tab_and_the_category(visible):
    rows, _ = visible
    rows.append(connection("mail"))

    by_category = await http.list_apps(ME, category="communication")
    by_tab = await http.list_apps(ME, tab="connected")

    assert [app.id for app in by_category.apps] == ["mail", "bot"]
    assert by_category.counts == {"all": 2, "connected": 1, "shared": 0}
    assert [(c.id, c.count) for c in by_tab.categories] == [("communication", 1)]


@pytest.mark.parametrize(("q", "expected"), [("MAIL", ["mail"]), ("documents", ["docs"]), ("  bot  ", ["bot"]), ("nothing", []), ("hidden", [])])
async def test_the_search_matches_name_id_and_description_of_offered_apps_only(visible, q, expected):
    assert [app.id for app in (await http.list_apps(ME, q=q)).apps] == expected


async def test_a_search_longer_than_100_characters_is_cut_not_refused(visible):
    assert (await http.list_apps(ME, q="m" + "x" * 300)).apps == ()


async def test_an_apps_page_lists_my_accounts_and_the_teams_never_someone_elses(visible):
    rows, _ = visible
    rows += [connection("mail", label="Work"), connection("mail", owner=None, granted=("mail.read", "mail.send")), connection("docs")]

    detail = await http.app_detail(ME, "mail")

    assert (detail.method, detail.configured, detail.can_manage_team) == ("oauth2", True, False)
    assert [(a.name, a.label, a.missing_scopes) for a in detail.yours] == [("Work", "Work", ("mail.send",))]
    assert [a.missing_scopes for a in detail.team] == [()]
    assert [a.blocked_tools for a in (*detail.yours, *detail.team)] == [("Send an email",), ()], "a person reads tool names, not scopes"


async def test_a_tool_says_its_kind_whether_it_asks_first_and_its_arguments(visible):
    tools = {tool.tool_id: tool for tool in (await http.app_detail(ME, "mail")).tools}

    search, send = tools["MAIL_SEARCH"], tools["MAIL_SEND"]
    assert (search.title, search.tier, search.asks_first) == ("Search emails", "read_only", False)
    assert (send.tier, send.asks_first) == ("outward", True)
    assert [(a.name, a.type, a.required, a.description) for a in search.arguments] == [
        ("query", "string", True, "Gmail search syntax."), ("max_results", "integer", False, ""),
    ]
    assert [(a.name, a.type, a.required) for a in send.arguments] == [
        ("to", "array<string>", True), ("kind", "one of: plain | html", False), ("reply_to", "string", False),
    ]


@pytest.mark.parametrize("app_id", ["hidden", "nope", "../etc"])
async def test_an_app_not_offered_is_not_found(visible, app_id):
    with pytest.raises(http.AppNotOfferedError):
        await http.app_detail(ME, app_id)


async def test_a_secret_app_says_so(visible):
    assert (await http.app_detail(ME, "bot")).method == "secret"


@pytest.mark.parametrize("app_id", ["mail", "../../etc/passwd", "<script>", ""])
def test_a_logo_is_an_svg_and_no_caller_text_reaches_it(app_id):
    svg = http.logo(app_id).decode()

    assert svg.startswith("<svg") and "script" not in svg and "passwd" not in svg and "<scr" not in svg.split(">", 1)[1]


def test_the_lettermark_is_the_first_letter():
    assert 'aria-label="G"' in http.lettermark("gmail").decode()
    assert 'aria-label="?"' in http.lettermark("").decode()


def test_unconfigured_reading_refuses():
    host.unconfigure()

    with pytest.raises(connected_apps.ConnectionsNotConfiguredError):
        http.offered_app("mail", host.settings())
