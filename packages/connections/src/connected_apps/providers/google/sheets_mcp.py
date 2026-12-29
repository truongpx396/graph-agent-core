"""The Google Sheets tools over Google's MCP servers (`sheets.py` runs them over the REST API). A spreadsheet is made by the Drive server.

**No cell is written here.** `update_values` takes a text as if a person typed it, and has no choice to say otherwise: live, `008` was stored as the
number 8. So a code loses its zeros, `1/2` can become a date and a text that starts with `=` a formula, none of which the card said. The REST call
stores what it is given (`RAW`). `append_values` has the same want of a choice, and does not say whether it inserts rows or writes over what is below.
"""
import uuid
from typing import Any

from connected_apps.catalog.googlesheets import CreateSpreadsheet, GetValues
from connected_apps.providers.google import drive_mcp
from connected_apps.providers.google.files import SPREADSHEET, made
from connected_apps.providers.google.mcp import Mcp, runner
from connected_apps.providers.google.sheets import (
    EMPTY,
    cells_text,
    no_such_sheet,
    quoted_range,
    start_of,
)
from connected_apps.providers.types import ToolRunner

SERVER = "https://sheetsmcp.googleapis.com/mcp/v1"


async def _about(sheets: Mcp, spreadsheet_id: str) -> tuple[str, list[str]]:
    found = await sheets.look("get_spreadsheet", spreadsheetId=spreadsheet_id, fields=["properties.title", "sheets.properties.title"])
    about: dict[str, Any] = found.get("content") or found
    names = [str((sheet.get("properties") or {}).get("title")) for sheet in about.get("sheets") or []]
    return str((about.get("properties") or {}).get("title") or ""), names


async def _get(sheets: Mcp, args: GetValues, key: uuid.UUID) -> str:
    title, names = await _about(sheets, args.spreadsheet_id)
    if args.range and (wrong := no_such_sheet(args.range, names)):
        return f"Nothing was read: {wrong}"
    cells = quoted_range(args.range, names) if args.range else start_of(names)
    found = await sheets.look("get_values", spreadsheetId=args.spreadsheet_id, range=cells)
    return cells_text(title, names, cells, found)


async def _create(drive: Mcp, args: CreateSpreadsheet, key: uuid.UUID) -> str:
    return made("spreadsheet", await drive_mcp.create(drive, key, title=args.title, mime_type=SPREADSHEET)) + EMPTY


RUNNERS: dict[str, ToolRunner] = {
    "GSHEETS_GET_VALUES": runner("Google Sheets", SERVER, _get),
    "GSHEETS_CREATE_SPREADSHEET": runner("Google Sheets", drive_mcp.SERVER, _create),
}
