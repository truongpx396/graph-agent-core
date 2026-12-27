"""Notion: who connected, and what runs the tools (`catalog/notion.py`).

A database is a container; its rows and columns are in a *data source* inside it, with an id of its own (developers.notion.com/docs/upgrade-guide-2025-09-03).
Search gives the data source's id and a link the database's, so either is taken here. Both writes are exactly-once only through the host's own guard: Notion
documents no key, and says a write answered 503 may have been saved (reference/errors), which `Api.write` reports as an outcome nobody knows.
"""
import asyncio
import re
import uuid
from collections.abc import Mapping
from typing import Any, ClassVar

import httpx

from connected_apps.catalog.notion import (
    AppendToPage,
    CreatePage,
    GetPage,
    QueryDatabase,
    Search,
)
from connected_apps.providers import oauth
from connected_apps.providers.api import Api, another, runner, same_words
from connected_apps.providers.types import AccountInfo, ToolRunner

BASE = "https://api.notion.com/v1"
_MARKDOWN = {"markdown_version": "v2"}
_BEGINS_PAGES, _BEGINS_CHARS = 5, 160  # Notion allows about three requests a second, with bursts
_NOT_THAT_KIND = (400, 404)  # an id of something else: 404, or 400 when Notion knows it as the other kind
_YES, _NO = frozenset({"yes", "true", "1", "checked"}), frozenset({"no", "false", "0", "unchecked"})
_AS_TEXT = frozenset({"title", "rich_text", "url", "email", "phone_number", "select", "status", "date"})


class Notion(Api):
    provider = "notion"
    headers: ClassVar[dict[str, str]] = {"Notion-Version": oauth.NOTION_VERSION}


class _SeveralTablesError(Exception):
    """A database of several tables: which one was meant is for whoever asked."""

    def __init__(self, tables: list[dict[str, Any]]) -> None:
        super().__init__("several tables")
        self.words = "This database has several tables. Use the id of one: " + "; ".join(f"{t.get('name')} (id {t.get('id')})" for t in tables)


async def identify(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    """The person in the workspace, not Notion's `bot_id`: whether that is the same when they sign in again is not documented, and a reconnect must end on
    the same account."""
    access, workspace = tokens.get("access_token"), tokens.get("workspace_id")
    owner = tokens.get("owner")
    user = (owner.get("user") if isinstance(owner, dict) else None) or {}
    who = user.get("id") or tokens.get("bot_id")
    if not (access and workspace and who):
        raise oauth.ProviderError("notion", "refused")
    email = (user.get("person") or {}).get("email") or user.get("name")
    name = str(tokens.get("workspace_name") or "Notion")
    # A connection with no refresh token lives as long as its access token: refused once, it needs the person again.
    return AccountInfo(
        provider_account_id=f"{workspace}/{who}", display_name=f"{name} ({email})" if email else name, granted_scopes=(),
        secret=str(tokens.get("refresh_token") or access), access_token=str(access),
    )


def _plain(rich: Any) -> str:
    return "".join(str(part.get("plain_text") or "") for part in rich or [])


def _title(item: Mapping[str, Any]) -> str:
    """Of a page, whose title is a property under any name, or of a data source."""
    if isinstance(item.get("title"), list):
        return _plain(item["title"])
    return next((_plain(p.get("title")) for p in (item.get("properties") or {}).values() if p.get("type") == "title"), "")


def _value(prop: Mapping[str, Any]) -> str:
    """A cell as a person reads it. A kind not listed here is left out rather than shown as code."""
    kind = str(prop.get("type"))
    value = prop.get(kind)
    if value is None or value == []:
        return ""
    match kind:
        case "title" | "rich_text":
            return " ".join(_plain(value).split())
        case "number" | "url" | "email" | "phone_number" | "created_time" | "last_edited_time":
            return str(value)
        case "checkbox":
            return "yes" if value else "no"
        case "select" | "status":
            return str(value.get("name"))
        case "multi_select" | "files":
            return ", ".join(str(one.get("name")) for one in value)
        case "people":
            return ", ".join(str(one.get("name") or "someone") for one in value)
        case "date":
            return f"{value.get('start')} to {value['end']}" if value.get("end") else str(value.get("start"))
        case "relation":
            return f"{len(value)} linked page(s)"
        case "unique_id":
            return "-".join(str(part) for part in (value.get("prefix"), value.get("number")) if part is not None)
        case "formula":
            inner = value.get(value.get("type"))
            return str(inner.get("start")) if isinstance(inner, dict) else "" if inner is None else str(inner)
    return ""


def _cells(properties: Mapping[str, Any], *, title: bool) -> list[str]:
    return [f"{name}: {value}" for name, prop in properties.items() if (title or prop.get("type") != "title") and (value := _value(prop))]


async def _begins(notion: Notion, item: Mapping[str, Any]) -> str:
    """How a page's text starts. Nothing for a database, or for a page that cannot be read: it is a hint beside a title, not an answer."""
    if item.get("object") != "page":
        return ""
    try:
        body = await notion.read(f"/pages/{item.get('id')}/markdown", params=_MARKDOWN)
    except oauth.ProviderError:
        return ""
    return " ".join(str(body.get("markdown") or "").split())[:_BEGINS_CHARS]


async def _search(notion: Notion, args: Search, key: uuid.UUID) -> str:
    asked: dict[str, Any] = {"page_size": args.max_results or 10}
    if args.kind:
        asked["filter"] = {"property": "object", "value": "data_source" if args.kind == "database" else "page"}
    latest = asked | {"sort": {"timestamp": "last_edited_time", "direction": "descending"}}
    found = await notion.read("/search", json=asked | {"query": args.query} if args.query else latest)
    no_title = bool(args.query) and not found.get("results")
    if no_title:
        # Notion looks at titles only. A person names a page by what it is about, and "nothing matches" was then read as "it does not exist" (seen live).
        found = await notion.read("/search", json=latest)
    items: list[dict[str, Any]] = found.get("results") or []
    # No title says what was asked for, so the choice among these must rest on their text: a small model takes the first title that sounds right.
    begins = [""] * len(items)
    if no_title:
        begins[:_BEGINS_PAGES] = await asyncio.gather(*(_begins(notion, item) for item in items[:_BEGINS_PAGES]))
    lines = [
        f"- id {item.get('id')} | {_title(item) or '(no title)'} | {'database' if item.get('object') == 'data_source' else 'page'}"
        f" | changed {str(item.get('last_edited_time') or 'unknown')[:10]}" + (f" | begins: {start}" if start else "")
        for item, start in zip(items, begins, strict=True)
    ]
    if not lines:
        return "Nothing is shared with this connection. Only pages the person shared with it can be found: in Notion, a page's own menu adds the connection."
    about = f"{len(lines)} found:"
    if no_title:
        about = f"No title matches {args.query!r}, and Notion searches titles only, not the text. These {len(lines)} changed last; one may be about it:"
    return "\n".join([about, *lines, *(["More match than are listed."] if found.get("has_more") else [])])


async def _page(notion: Notion, args: GetPage, key: uuid.UUID) -> str:
    try:
        page = await notion.read(f"/pages/{args.page_id}")
    except oauth.ProviderError as exc:
        if exc.status not in _NOT_THAT_KIND or not await _is_database(notion, args.page_id):
            raise
        return "That is a database, not a page: read it with notion_query_database."  # a link does not say which, and "nothing with that id" ended the search
    body = await notion.read(f"/pages/{args.page_id}/markdown", params=_MARKDOWN)
    lines = [f"Title: {_title(page) or '(no title)'}", *_cells(page.get("properties") or {}, title=False)]
    if body.get("truncated"):
        lines.append("This is only part of the page: it is very long.")
    return "\n".join([*lines, "", str(body.get("markdown") or "").strip() or "(no text)"])


async def _is_database(notion: Notion, item_id: str) -> bool:
    try:
        await _table(notion, item_id)
    except oauth.ProviderError:
        return False
    except _SeveralTablesError:
        pass
    return True


async def _table(notion: Notion, item_id: str) -> dict[str, Any]:
    """The data source of this id, or the only one of the database of this id."""
    try:
        return await notion.read(f"/data_sources/{item_id}")
    except oauth.ProviderError as exc:
        if exc.status not in _NOT_THAT_KIND:
            raise
    tables = (await notion.read(f"/databases/{item_id}")).get("data_sources") or []
    if len(tables) > 1:
        raise _SeveralTablesError(tables)
    if not tables:
        raise oauth.ProviderError("notion", "refused", 404)
    return await notion.read(f"/data_sources/{tables[0]['id']}")


def _column(name: str, prop: Mapping[str, Any]) -> str:
    kind = str(prop.get("type"))
    options = (prop.get(kind) or {}).get("options") if kind in ("select", "status", "multi_select") else None
    return f"{name} ({kind.replace('_', ' ')}{': ' + ', '.join(str(o.get('name')) for o in options) if options else ''})"


def _filter(columns: Mapping[str, Any], name: str, wanted: str) -> dict[str, Any] | str:
    """Notion wants the column's type in the filter, and a value of that type. Words instead of a filter when it cannot be made."""
    found = next((column for column in columns if same_words(column, name)), None)
    if found is None:
        return f"There is no column {name!r}. The columns are {', '.join(columns)}."
    kind = str(columns[found].get("type"))
    if kind in _AS_TEXT:
        return {"property": found, kind: {"equals": wanted}}
    if kind == "multi_select":
        return {"property": found, kind: {"contains": wanted}}
    if kind == "checkbox" and wanted.strip().lower() in _YES | _NO:
        return {"property": found, kind: {"equals": wanted.strip().lower() in _YES}}
    if kind == "number" and re.fullmatch(r"-?\d+(\.\d+)?", wanted.strip()):
        return {"property": found, kind: {"equals": float(wanted)}}
    if kind in ("checkbox", "number"):
        return f"{found} is a {kind}, and {wanted!r} is not one."
    return f"Rows cannot be chosen by {found}, a {kind.replace('_', ' ')}. Read them all instead."


async def _query(notion: Notion, args: QueryDatabase, key: uuid.UUID) -> str:
    try:
        table = await _table(notion, args.database_id)
    except _SeveralTablesError as several:
        return several.words
    columns = table.get("properties") or {}
    asked: dict[str, Any] = {"page_size": args.max_results or 25}
    if args.filter_property is not None and args.filter_equals is not None:
        chosen = _filter(columns, args.filter_property, args.filter_equals)
        if isinstance(chosen, str):
            return chosen
        asked["filter"] = chosen
    found = await notion.read(f"/data_sources/{table['id']}/query", json=asked)
    lines = [f"- id {row.get('id')} | " + " | ".join(_cells(row.get("properties") or {}, title=True)) for row in found.get("results") or []]
    about = [f"Database: {_title(table) or '(no title)'}", "Columns: " + "; ".join(_column(name, prop) for name, prop in columns.items()), ""]
    return "\n".join([*about, *(lines or ["No row matches."]), *(["More rows match than are listed."] if found.get("has_more") else [])])


def _body(title: str, content: str) -> str:
    """The text of a new page as Notion must be sent it. Notion drops a leading `# heading` that is the text's only one, taking it for the page's title even when
    it is given a title (seen live; its documentation says so only of a page sent without one). An empty paragraph in front keeps it; `<p />` is Notion's."""
    leading = re.match(r"\s*#[ \t]+(.+)", content)
    return content if leading is None or same_words(leading[1], title) else f"<p />\n{content}"


async def _create(notion: Notion, args: CreatePage, key: uuid.UUID) -> str:
    title_column = "title"
    try:
        parent = await notion.read(f"/pages/{args.parent_id}")
        where = {"type": "page_id", "page_id": args.parent_id}
    except oauth.ProviderError as exc:
        if exc.status not in _NOT_THAT_KIND:
            raise
        try:
            parent = await _table(notion, args.parent_id)
        except _SeveralTablesError as several:
            return f"Nothing was done. {several.words}"
        where = {"type": "data_source_id", "data_source_id": str(parent["id"])}
        title_column = next((name for name, prop in (parent.get("properties") or {}).items() if prop.get("type") == "title"), "title")
    if not same_words(args.parent_title, _title(parent)):
        return another("page or database", args.parent_title, _title(parent))
    page: dict[str, Any] = {"parent": where, "properties": {title_column: {"title": [{"type": "text", "text": {"content": args.title}}]}}}
    if args.content:
        page |= {"markdown": _body(args.title, args.content), **_MARKDOWN}
    made = await notion.write("POST", "/pages", json=page)
    return f"Made the page {args.title!r} (id {made.get('id')})." + (f" {made['url']}" if made.get("url") else "")


async def _append(notion: Notion, args: AppendToPage, key: uuid.UUID) -> str:
    title = _title(await notion.read(f"/pages/{args.page_id}"))
    if not same_words(args.title, title):
        return another("page", args.title, title)
    await notion.write("PATCH", f"/pages/{args.page_id}/markdown", json={
        **_MARKDOWN, "type": "insert_content", "insert_content": {"content": args.content, "position": {"type": "end"}}})
    return f"Added the text to the end of {title!r}."


RUNNERS: dict[str, ToolRunner] = {
    "NOTION_SEARCH": runner(Notion, BASE, _search),
    "NOTION_GET_PAGE": runner(Notion, BASE, _page),
    "NOTION_QUERY_DATABASE": runner(Notion, BASE, _query),
    "NOTION_CREATE_PAGE": runner(Notion, BASE, _create),
    "NOTION_APPEND_TO_PAGE": runner(Notion, BASE, _append),
}
