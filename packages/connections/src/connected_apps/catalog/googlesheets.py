"""Google Sheets: four tools (specs/038 data-model.md). What runs them is `providers/google/sheets.py`.

What a write puts in a cell is a number or a text, never a formula: one that reads the sheet and calls an address (`IMPORTDATA`) would send the
person's figures out, from a card that shows it as one cell among many.
"""
from collections.abc import Mapping
from typing import Annotated

from pydantic import Field, StringConstraints

from connected_apps.catalog.fields import Args, rows, text
from connected_apps.catalog.gmail import IDENTITY_SCOPES
from connected_apps.catalog.googlefiles import DRIVE_FILE, SPREADSHEETS, FileId
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

_NEEDS = frozenset({SPREADSHEETS})
_TITLE = "The spreadsheet's title as it was read: the person approving sees it, and it is checked"

Cell = Annotated[str, StringConstraints(max_length=5_000)]
Rows = Annotated[list[Annotated[list[Cell], Field(max_length=50)]], Field(min_length=1, max_length=500)]


class GetValues(Args):
    spreadsheet_id: FileId = Field(description="The spreadsheet's id or link")
    range: str | None = Field(max_length=100, description="A1 notation, e.g. Budget!A1:F50, or a sheet's name. Null for the start of the first sheet")


class CreateSpreadsheet(Args):
    title: str = Field(min_length=1, max_length=300)


class _Write(Args):
    spreadsheet_id: FileId = Field(description="The spreadsheet's id or link")
    title: str = Field(max_length=300, description=_TITLE)


class AppendRows(_Write):
    range: str = Field(min_length=1, max_length=100, description="Where the table is: the sheet's name, or its columns, e.g. Budget!A:F")
    rows: Rows = Field(description="Each row's cells, in the table's column order. Plain numbers become numbers; anything else, dates and formulas too, stays text")


class UpdateRange(_Write):
    range: str = Field(min_length=1, max_length=100, description="The cells to replace, e.g. Budget!B2:C5")
    rows: Rows = Field(description="The new cells, row by row, as in gsheets_append_rows. An empty text clears a cell")


def _table(args: Mapping[str, object]) -> str:
    given = args.get("rows")
    if not isinstance(given, list):
        return text(args, "rows")
    lines = [" | ".join(str(cell) for cell in row) if isinstance(row, list) else str(row) for row in given]
    return "\n".join([f"{len(lines)} rows:", *lines] if len(lines) > 1 else lines)


def _in_words(args: Mapping[str, object]) -> str:
    return f"{text(args, 'range')} of {text(args, 'title')!r}"


GOOGLE_SHEETS = AppDefinition(
    id="googlesheets", name="Google Sheets", category="Productivity", logo="googlesheets.svg", tool_prefix="GSHEETS_",
    description="Read your spreadsheets, and make one, add rows or change cells once you approve.",
    method=OAuth2Method(provider="google", scopes=(*IDENTITY_SCOPES, SPREADSHEETS, DRIVE_FILE)), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "GSHEETS_GET_VALUES", "Read cells",
            "Read cells of a Google spreadsheet, with its title and the names of its sheets. Read before you write: a write needs them.",
            "read_only", GetValues, _NEEDS,
        ),
        ToolDefinition(
            "GSHEETS_CREATE_SPREADSHEET", "Create a spreadsheet", "Make an empty Google spreadsheet, with no column names. Add them as its first row, with the rest, in gsheets_append_rows.",
            "mutating", CreateSpreadsheet, frozenset({DRIVE_FILE}), idempotency="target_key",
            rows=lambda args: rows(("Spreadsheet", text(args, "title"))),
            describe=lambda args, account: f"Make the spreadsheet {text(args, 'title')!r} in {account}",
        ),
        ToolDefinition(
            "GSHEETS_APPEND_ROWS", "Add rows", "Add rows below a table in a Google spreadsheet. Nothing already there is changed.",
            "mutating", AppendRows, _NEEDS, idempotency="first_layer_only",
            rows=lambda args: rows(("Spreadsheet", text(args, "title")), ("Below", text(args, "range")), ("New rows", _table(args))),
            describe=lambda args, account: f"Add rows below {_in_words(args)} in {account}: {_table(args)}",
        ),
        ToolDefinition(
            "GSHEETS_UPDATE_RANGE", "Change cells", "Replace the cells of a range in a Google spreadsheet. What was in them is overwritten: read them first.",
            "mutating", UpdateRange, _NEEDS, idempotency="natural",
            rows=lambda args: rows(("Spreadsheet", text(args, "title")), ("Overwrites", text(args, "range")), ("New cells", _table(args))),
            describe=lambda args, account: f"Overwrite {_in_words(args)} in {account} with: {_table(args)}",
        ),
    ),
)
