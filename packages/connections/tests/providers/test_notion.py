"""Notion: who connected, and the five tools. A database's rows are in a data source inside it, and only the page the card named is written to."""
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from connected_apps import flows, host, manage, runner
from connected_apps.catalog import registry
from connected_apps.host import Identity
from connected_apps.providers import OutcomeUnknownError, notion, oauth
from connected_apps.vault import Vault

from ..memory import configure
from .google import FakeGoogle, body, query
from .google import run as run_tool

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
PAGE, BASE_ID, TABLE = "1429989f-e8ac-4eff-bc8f-57f56486db54", "842a0286-cef0-46a8-abba-eac4c8ca644e", "9c1a0286-cef0-46a8-abba-eac4c8ca0000"
ACCESS, REFRESH, RENEWED = "ntn_" + "access" * 4, "nrt_" + "refresh" * 4, "ntn_" + "renewed" * 4


def words(text: str) -> list[dict]:
    return [{"type": "text", "plain_text": text}]


def page(title: str, **properties) -> dict:
    return {"object": "page", "id": PAGE, "last_edited_time": "2026-12-20T08:00:00.000Z", "url": "https://app.notion.com/p/x",
            "properties": {"Name": {"id": "title", "type": "title", "title": words(title)}, **properties}}


def options(*names: str) -> dict:
    return {"options": [{"name": name} for name in names]}


def table(title: str = "Tasks") -> dict:
    return {"object": "data_source", "id": TABLE, "title": words(title), "properties": {
        "Task": {"type": "title", "title": {}}, "Status": {"type": "status", "status": options("Not started", "Done")}, "Cost": {"type": "number", "number": {}},
        "Paid": {"type": "checkbox", "checkbox": {}}, "Tags": {"type": "multi_select", "multi_select": options("home")}, "Owner": {"type": "people", "people": {}}}}


@pytest.fixture
def fake():
    """The stand-in for Google's APIs answers by method and path, which is all Notion's need too."""
    found = FakeGoogle()
    found.on("GET", f"/v1/pages/{PAGE}", page("Plan"))
    found.on("GET", f"/v1/data_sources/{TABLE}", table())
    for missing in (f"/v1/pages/{TABLE}", f"/v1/pages/{BASE_ID}", f"/v1/data_sources/{BASE_ID}"):
        found.on("GET", missing, 404)
    found.on("GET", f"/v1/databases/{BASE_ID}", {"data_sources": [{"id": TABLE, "name": "Tasks"}]})
    found.on("POST", "/v1/pages", {"id": "new", "url": "https://app.notion.com/p/new"})
    found.on("PATCH", f"/v1/pages/{PAGE}/markdown", {"object": "page_markdown"})
    return found


async def test_a_search_lists_pages_and_databases_with_their_titles(fake):
    fake.on("POST", "/v1/search", {"has_more": True, "results": [page("Plan"), table()]})

    text = await run_tool(fake, "NOTION_SEARCH", query="plan", kind="database", max_results=5)

    assert body(fake.requests[0]) == {"page_size": 5, "query": "plan", "filter": {"property": "object", "value": "data_source"}}
    assert fake.requests[0].headers["notion-version"] == "2026-03-11"
    assert f"- id {PAGE} | Plan | page | changed 2026-12-20" in text and f"- id {TABLE} | Tasks | database" in text and "More match" in text


async def test_with_no_words_what_changed_last_comes_first_and_nothing_found_says_why(fake):
    fake.on("POST", "/v1/search", {"results": []})

    assert "Nothing is shared with this connection" in await run_tool(fake, "NOTION_SEARCH")
    assert body(fake.requests[0]) == {"page_size": 10, "sort": {"timestamp": "last_edited_time", "direction": "descending"}}


async def test_words_in_no_title_list_what_changed_last_instead_of_ending_the_search(fake):
    fake.on("POST", "/v1/search", lambda request: {"results": [] if "query" in body(request) else [page("Agent live check"), table()]})
    fake.on("GET", f"/v1/pages/{PAGE}/markdown", {"markdown": "The office moves\non 15 January." + " More." * 50})

    text = await run_tool(fake, "NOTION_SEARCH", query="office {move}", kind="page")

    assert "No title matches 'office {move}'" in text and "titles only" in text and f"- id {PAGE} | Agent live check | page" in text
    assert "| begins: The office moves on 15 January. More." in text and len(text.splitlines()[1]) < 300 and "begins" not in text.splitlines()[2]
    only_pages = {"page_size": 10, "filter": {"property": "object", "value": "page"}}
    assert [body(r) for r in fake.requests[:2]] == [
        only_pages | {"query": "office {move}"}, only_pages | {"sort": {"timestamp": "last_edited_time", "direction": "descending"}}]


async def test_a_page_whose_text_cannot_be_read_is_still_listed(fake):
    fake.on("POST", "/v1/search", lambda request: {"results": [] if "query" in body(request) else [page("Plan")]})
    fake.on("GET", f"/v1/pages/{PAGE}/markdown", 404)

    text = await run_tool(fake, "NOTION_SEARCH", query="budget")

    assert text.splitlines()[1] == f"- id {PAGE} | Plan | page | changed 2026-12-20"


async def test_a_connection_that_sees_nothing_says_how_to_share_a_page_with_it(fake):
    fake.on("POST", "/v1/search", {"results": []})

    assert "Nothing is shared with this connection" in await run_tool(fake, "NOTION_SEARCH", query="plan")


async def test_a_page_is_read_as_its_title_its_properties_and_its_text(fake):
    fake.on("GET", f"/v1/pages/{PAGE}", page(
        "Plan", Due={"type": "date", "date": {"start": "2026-12-28", "end": None}}, Status={"type": "status", "status": {"name": "Done"}},
        Empty={"type": "select", "select": None}, Odd={"type": "rollup", "rollup": {"type": "array"}}))
    fake.on("GET", f"/v1/pages/{PAGE}/markdown", {"markdown": "# Goals\nGrow\n", "truncated": True})

    text = await run_tool(fake, "NOTION_GET_PAGE", page_id=PAGE)

    assert text == "Title: Plan\nDue: 2026-12-28\nStatus: Done\nThis is only part of the page: it is very long.\n\n# Goals\nGrow"
    assert query(fake.requests[-1]) == {"markdown_version": ["v2"]}


@pytest.mark.parametrize(("prop", "shown"), [
    ({"type": "rich_text", "rich_text": words("two\nlines")}, "two lines"), ({"type": "number", "number": 0}, "0"), ({"type": "checkbox", "checkbox": False}, "no"),
    ({"type": "multi_select", "multi_select": [{"name": "a"}, {"name": "b"}]}, "a, b"), ({"type": "people", "people": [{"name": "Lan"}, {"id": "u"}]}, "Lan, someone"),
    ({"type": "date", "date": {"start": "2026-12-28", "end": "2026-12-30"}}, "2026-12-28 to 2026-12-30"), ({"type": "relation", "relation": [{"id": "x"}]}, "1 linked page(s)"),
    ({"type": "unique_id", "unique_id": {"number": 42, "prefix": "TASK"}}, "TASK-42"), ({"type": "unique_id", "unique_id": {"number": 7, "prefix": None}}, "7"),
    ({"type": "formula", "formula": {"type": "number", "number": 16}}, "16"), ({"type": "formula", "formula": {"type": "date", "date": {"start": "2026-01-01"}}}, "2026-01-01"),
    ({"type": "formula", "formula": {"type": "string", "string": None}}, ""), ({"type": "email", "email": None}, ""), ({"type": "button", "button": {}}, "")])
def test_a_cell_is_shown_as_a_person_reads_it(prop, shown):
    assert notion._value(prop) == shown


@pytest.mark.parametrize("given", [TABLE, BASE_ID, f"https://www.notion.so/acme/{BASE_ID.replace('-', '')}?v={PAGE.replace('-', '')}"])
async def test_a_database_is_read_by_either_of_its_ids_or_its_link(fake, given):
    fake.on("POST", f"/v1/data_sources/{TABLE}/query", {"has_more": False, "results": [
        {"id": "r1", "properties": {"Task": {"type": "title", "title": words("Rent")}, "Cost": {"type": "number", "number": 1200}}}]})

    text = await run_tool(fake, "NOTION_QUERY_DATABASE", database_id=given)

    assert text.splitlines() == [
        "Database: Tasks", "Columns: Task (title); Status (status: Not started, Done); Cost (number); Paid (checkbox); Tags (multi select: home); Owner (people)", "",
        "- id r1 | Task: Rent | Cost: 1200"]
    assert body(fake.requests[-1]) == {"page_size": 25}


@pytest.mark.parametrize(("column", "wanted", "asked"), [
    ("status", "Done", {"property": "Status", "status": {"equals": "Done"}}), ("Task", "Rent", {"property": "Task", "title": {"equals": "Rent"}}),
    ("Cost", "1200", {"property": "Cost", "number": {"equals": 1200.0}}), ("Paid", "No", {"property": "Paid", "checkbox": {"equals": False}}),
    ("Tags", "home", {"property": "Tags", "multi_select": {"contains": "home"}})])
async def test_a_filter_is_made_from_the_columns_own_type(fake, column, wanted, asked):
    fake.on("POST", f"/v1/data_sources/{TABLE}/query", {"results": []})

    assert "No row matches" in await run_tool(fake, "NOTION_QUERY_DATABASE", database_id=TABLE, filter_property=column, filter_equals=wanted)
    assert body(fake.requests[-1])["filter"] == asked


@pytest.mark.parametrize(("column", "wanted", "said"), [
    ("Price", "1", "The columns are Task, Status"), ("Cost", "cheap", "is a number"), ("Paid", "maybe", "is a checkbox"), ("Owner", "Lan", "cannot be chosen by Owner")])
async def test_a_filter_that_cannot_be_made_is_said_and_not_sent(fake, column, wanted, said):
    assert said in await run_tool(fake, "NOTION_QUERY_DATABASE", database_id=TABLE, filter_property=column, filter_equals=wanted)
    assert [r.method for r in fake.requests] == ["GET"]


async def test_a_database_of_several_tables_asks_which(fake):
    fake.on("GET", f"/v1/databases/{BASE_ID}", {"data_sources": [{"id": TABLE, "name": "Tasks"}, {"id": "t2", "name": "Old"}]})

    assert f"Tasks (id {TABLE}); Old (id t2)" in await run_tool(fake, "NOTION_QUERY_DATABASE", database_id=BASE_ID)
    made = await run_tool(fake, "NOTION_CREATE_PAGE", parent_id=BASE_ID, parent_title="Tasks", title="Rent")
    assert made.startswith("Nothing was done") and not fake.sent("POST", "/pages")


async def test_a_page_is_made_inside_the_page_the_card_named(fake):
    text = await run_tool(fake, "NOTION_CREATE_PAGE", parent_id=PAGE, parent_title="plan", title="Notes", content="## To do\n- call")

    assert body(fake.requests[-1]) == {
        "parent": {"type": "page_id", "page_id": PAGE}, "properties": {"title": {"title": [{"type": "text", "text": {"content": "Notes"}}]}},
        "markdown": "## To do\n- call", "markdown_version": "v2"}
    assert text == "Made the page 'Notes' (id new). https://app.notion.com/p/new"


async def test_a_row_is_made_under_the_databases_own_title_column(fake):
    await run_tool(fake, "NOTION_CREATE_PAGE", parent_id=BASE_ID, parent_title="Tasks", title="Rent")

    assert body(fake.requests[-1]) == {
        "parent": {"type": "data_source_id", "data_source_id": TABLE}, "properties": {"Task": {"title": [{"type": "text", "text": {"content": "Rent"}}]}}}


@pytest.mark.parametrize(("content", "sent"), [
    ("# Before\n- pack", "<p />\n# Before\n- pack"), ("\n# Before", "<p />\n\n# Before"), ("# moving  List\n- pack", "# moving  List\n- pack"),
    ("Intro\n# Before", "Intro\n# Before"), ("## Before", "## Before"), ("#tag", "#tag")])
async def test_a_heading_that_starts_a_new_pages_text_is_not_lost_as_its_title(fake, content, sent):
    """Notion drops a leading `# heading` that is the only one, even when it is given a title: the person had approved a text with it."""
    await run_tool(fake, "NOTION_CREATE_PAGE", parent_id=PAGE, parent_title="Plan", title="Moving list", content=content)

    assert body(fake.requests[-1])["markdown"] == sent


async def test_text_goes_to_the_end_of_the_page_the_card_named(fake):
    assert await run_tool(fake, "NOTION_APPEND_TO_PAGE", page_id=PAGE, title="Plan", content="Next") == "Added the text to the end of 'Plan'."
    assert body(fake.requests[-1]) == {
        "markdown_version": "v2", "type": "insert_content", "insert_content": {"content": "Next", "position": {"type": "end"}}}


@pytest.mark.parametrize(("tool", "args"), [
    ("NOTION_CREATE_PAGE", {"parent_id": PAGE, "parent_title": "Diary", "title": "x"}), ("NOTION_APPEND_TO_PAGE", {"page_id": PAGE, "title": "Diary", "content": "x"})])
async def test_another_page_is_left_alone(fake, tool, args):
    assert (await run_tool(fake, tool, **args)).startswith("Nothing was done") and [r.method for r in fake.requests] == ["GET"]


async def test_a_write_answered_503_may_have_been_saved(fake):
    """Notion's own words: "A write can save its change and still return 503"."""
    fake.on("PATCH", f"/v1/pages/{PAGE}/markdown", 503)

    with pytest.raises(OutcomeUnknownError):
        await run_tool(fake, "NOTION_APPEND_TO_PAGE", page_id=PAGE, title="Plan", content="Next")


@pytest.mark.parametrize("database", [BASE_ID, TABLE])
async def test_a_database_read_as_a_page_says_which_tool_reads_it(fake, database):
    assert "read it with notion_query_database" in await run_tool(fake, "NOTION_GET_PAGE", page_id=database)


async def test_a_page_that_is_not_there_is_not_called_a_database(fake):
    gone = "00000000-e8ac-4eff-bc8f-57f56486db54"
    for path in ("pages", "data_sources", "databases"):
        fake.on("GET", f"/v1/{path}/{gone}", 404)

    with pytest.raises(oauth.ProviderError):
        await run_tool(fake, "NOTION_GET_PAGE", page_id=gone)


@pytest.mark.parametrize("given", [
    PAGE, PAGE.replace("-", ""), f"https://www.notion.so/acme/Cafe-plan-{PAGE.replace('-', '')}?pvs=4", f"https://app.notion.com/p/{PAGE.replace('-', '')}",
    f"https://www.notion.so/{TABLE.replace('-', '')}?v={BASE_ID.replace('-', '')}&p={PAGE.replace('-', '')}&pm=s", f"https://www.notion.so/{PAGE.replace('-', '')}#{BASE_ID.replace('-', '')}"])
def test_a_page_is_named_by_its_id_or_any_of_its_links(given):
    assert registry.tool("NOTION_GET_PAGE").args.model_validate({"page_id": given}).page_id == PAGE


@pytest.mark.parametrize("given", ["", "Plan", "https://example.com/x", PAGE[:-1]])
def test_what_names_no_page_is_refused(given):
    with pytest.raises(ValidationError):
        registry.tool("NOTION_GET_PAGE").args.model_validate({"page_id": given})


class Provider:
    """Notion's token and revoke endpoints and one search, which refuses every access token but `accepts`."""

    def __init__(self) -> None:
        self.accepts, self.requests = ACCESS, []
        self.tokens = {"access_token": ACCESS, "refresh_token": REFRESH, "bot_id": "b1", "workspace_id": "w1", "workspace_name": "Acme",
                       "owner": {"type": "user", "user": {"id": "u1", "person": {"email": "ana@example.com"}}}}
        self.renewed: tuple[int, dict] = (200, {"access_token": RENEWED, "refresh_token": "nrt_2"})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        sent = json.loads(request.content)
        if request.url.path == "/v1/oauth/token":
            status, answer = self.renewed if sent["grant_type"] == "refresh_token" else (200, self.tokens)
            return httpx.Response(status, json=answer)
        if request.url.path == "/v1/oauth/revoke":
            return httpx.Response(200, json={"request_id": "r"})
        ok = request.headers["authorization"] == f"Bearer {self.accepts}"
        return httpx.Response(200 if ok else 401, json={"results": [page("Plan")]} if ok else {"code": "unauthorized"})

    def asked(self, path: str) -> list[dict]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]


@pytest.fixture
def provider(monkeypatch):
    real, found = registry._APPS, Provider()
    found.memory, _ = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="notion", notion_oauth_client_id="id",
                                notion_oauth_client_secret="sec")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


async def connect(provider) -> tuple[dict, flows.Completed]:
    started = await flows.start_connect(ANA, "notion", "personal", "/#/apps/notion")
    asked = {k: v[0] for k, v in parse_qs(urlsplit(started.authorize_url).query).items()}
    return asked, await flows.complete_connect({"state": asked["state"], "code": "the-code"}, started.cookie)


async def search(connection) -> object:
    args = registry.tool("NOTION_SEARCH").args.model_validate({})
    return await runner.run(ANA, "NOTION_SEARCH", args, connection_id=connection.id, call_id="c1")


async def test_connecting_asks_for_no_scope_and_exchanges_the_code_as_json(provider):
    asked, done = await connect(provider)

    assert asked.keys() == {"client_id", "redirect_uri", "response_type", "state", "owner"} and asked["owner"] == "user"
    assert provider.asked("/v1/oauth/token") == [{"grant_type": "authorization_code", "code": "the-code", "redirect_uri": host.settings().redirect_uri}]
    assert provider.requests[0].headers["notion-version"] == "2026-03-11" and provider.requests[0].headers["authorization"].startswith("Basic ")
    assert done.error is None and done.connection.name == "Acme (ana@example.com)" and done.connection.provider_account_id == "w1/u1"


async def test_signing_in_again_is_the_same_account_even_under_another_bot_id(provider):
    _, first = await connect(provider)
    provider.tokens |= {"bot_id": "b2"}

    _, again = await connect(provider)

    assert again.connection.id == first.connection.id and len(provider.memory.rows) == 1


@pytest.mark.parametrize("missing", [{"access_token": None}, {"workspace_id": None}, {"owner": None, "bot_id": None}])
async def test_an_answer_that_does_not_say_whose_is_never_stored(provider, missing):
    provider.tokens |= missing

    _, done = await connect(provider)

    assert done.error == "provider_error" and provider.memory.rows == {}


async def test_a_token_with_no_expiry_is_used_until_it_is_refused(provider):
    """Before, a token whose expiry nobody told was refreshed at every call, and each refresh replaces both of Notion's tokens."""
    _, done = await connect(provider)

    assert "Plan" in await search(done.connection) and "Plan" in await search(done.connection)
    assert len(provider.asked("/v1/oauth/token")) == 1


async def test_a_refused_token_is_renewed_once_and_both_new_ones_are_kept(provider):
    _, done = await connect(provider)
    provider.accepts = RENEWED

    assert "Plan" in await search(done.connection)

    assert provider.asked("/v1/oauth/token")[1:] == [{"grant_type": "refresh_token", "refresh_token": REFRESH}]
    row, vault = provider.memory.rows[done.connection.id], Vault.from_settings(host.settings())
    assert vault.open(row["sealed_access_token"])[0] == RENEWED and vault.open(row["sealed_secret"])[0] == "nrt_2" and row["status"] == "active"


@pytest.mark.parametrize("renewed", [(400, {"error": "invalid_grant"}), (200, {"access_token": RENEWED, "refresh_token": "nrt_2"})])
async def test_access_taken_back_in_notion_needs_the_person_again(provider, renewed):
    _, done = await connect(provider)
    provider.accepts, provider.renewed = "nothing", renewed

    result = await search(done.connection)

    assert result.kind == "needs_reconnect" and provider.memory.rows[done.connection.id]["status"] == "needs_reconnect"
    assert len(provider.asked("/v1/search")) <= 2


async def test_disconnecting_withdraws_the_access_token(provider):
    _, done = await connect(provider)

    assert (await manage.disconnect(ANA, done.connection.id)).revoked_at_provider is True
    assert provider.asked("/v1/oauth/revoke") == [{"token": ACCESS}] and provider.memory.rows == {}


def test_every_call_names_the_version_it_was_written_against():
    assert notion.Notion.headers == dict(oauth.PROVIDERS["notion"].headers) == {"Notion-Version": "2026-03-11"}
