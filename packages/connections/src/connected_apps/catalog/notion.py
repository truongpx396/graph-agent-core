"""Notion: five tools (specs/038 data-model.md). What runs them is `providers/notion.py`.

No scopes. The person picks on Notion's page which of their pages the connection may see, and what a connection may do at all (read, insert, update) is set
once, by whoever registered it, in Notion's developer portal.
"""
import re
import uuid
from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, Field, StringConstraints, model_validator

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

_ID = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{8}-?(?:[0-9a-fA-F]{4}-?){3}[0-9a-fA-F]{12}(?![0-9a-fA-F])")


def _notion_id(value: str) -> str:
    """An id as Notion writes it, out of an id or a link. A link's id ends its path; `p=` names a page opened over a database, and `v=` only a view."""
    opened = re.search(r"[?&]p=([^&#]+)", value)
    found = _ID.findall(opened[1] if opened else re.split(r"[?#]", value)[0])
    if not found:
        raise ValueError("must be a Notion page's or database's id, or its link")
    return str(uuid.UUID(found[-1]))


NotionId = Annotated[str, StringConstraints(max_length=1_000, strip_whitespace=True), AfterValidator(_notion_id)]


class Search(Args):
    query: str | None = Field(max_length=200, description="Words in the title. Null for what changed last")
    kind: Literal["page", "database"] | None = Field(description="Null for both")
    max_results: int | None = Field(ge=1, le=50, description="Null for 10")


class GetPage(Args):
    page_id: NotionId = Field(description="The page's id or link")


class QueryDatabase(Args):
    database_id: NotionId = Field(description="The database's id or link")
    filter_property: str | None = Field(max_length=200, description="Only rows where this column, with filter_equals. Null for both: every row")
    filter_equals: str | None = Field(max_length=500, description="is this. A date is 2026-12-28, a checkbox yes or no")
    max_results: int | None = Field(ge=1, le=100, description="Null for 25")

    @model_validator(mode="after")
    def _both(self) -> Self:
        if (self.filter_property is None) != (self.filter_equals is None):
            raise ValueError("give both filter_property and filter_equals, or neither")
        return self


class CreatePage(Args):
    parent_id: NotionId = Field(description="The page or database to make it in: its id or link")
    parent_title: str = Field(max_length=500, description="That one's title as listed: the person approving sees it, and it is checked")
    title: str = Field(min_length=1, max_length=300)
    content: Prose | None = Field(max_length=50_000, description="The page's text, in Markdown, without the title. Null for an empty page")


class AppendToPage(Args):
    page_id: NotionId = Field(description="The page's id or link")
    title: str = Field(max_length=500, description="The page's title as listed: the person approving sees it, and it is checked")
    content: Prose = Field(min_length=1, max_length=50_000, description="In Markdown")


def _new_page(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return rows(("Page", text(args, "title")), ("Inside", text(args, "parent_title")), ("Text", prose(args, "content")))


NOTION = AppDefinition(
    id="notion", name="Notion", category="Productivity", logo="notion.svg", tool_prefix="NOTION_",
    description="Find and read the pages and databases you share, and make a page or add to one once you approve.",
    method=OAuth2Method(provider="notion", scopes=()), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "NOTION_SEARCH", "Search pages", "Find pages and databases by title in the connected Notion. Only those shared with the connection are found.",
            "read_only", Search,
        ),
        ToolDefinition("NOTION_GET_PAGE", "Read a page", "Read a Notion page: its title, its properties and its text.", "read_only", GetPage),
        ToolDefinition("NOTION_QUERY_DATABASE", "Read a database", "List the columns and the rows of a Notion database.", "read_only", QueryDatabase),
        ToolDefinition(
            "NOTION_CREATE_PAGE", "Create a page", "Make a page inside a Notion page, or a new row of a database (its title and text only).",
            "mutating", CreatePage, idempotency="first_layer_only", rows=_new_page,
            describe=lambda args, account: f"Make the page {text(args, 'title')!r} inside {text(args, 'parent_title')!r} in {account}. {prose(args, 'content')}",
        ),
        ToolDefinition(
            "NOTION_APPEND_TO_PAGE", "Add to a page", "Add text at the end of a Notion page. Nothing already there is changed.",
            "mutating", AppendToPage, idempotency="first_layer_only",
            rows=lambda args: rows(("Page", text(args, "title")), ("Text to add", prose(args, "content"))),
            describe=lambda args, account: f"Add to the end of {text(args, 'title')!r} in {account}: {prose(args, 'content')}",
        ),
    ),
)
