"""What runs the Google Sheets tools (`catalog/googlesheets.py`).

Adding rows is exactly-once only through the host's own guard: Google offers no key for it (research.md R8). The other two writes are the same state twice.
"""
import re
import uuid
from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import quote

from connected_apps.catalog.googlesheets import (
    AppendRows,
    CreateSpreadsheet,
    GetValues,
    UpdateRange,
)
from connected_apps.providers.api import another, runner, same_words
from connected_apps.providers.google.api import Google
from connected_apps.providers.google.files import DRIVE, SPREADSHEET, create, made
from connected_apps.providers.types import ToolRunner

BASE = "https://sheets.googleapis.com/v4/spreadsheets"
_START = "A1:Z200"
# Said here as well as in the description: a model that was given the columns added the rows alone, and then said the columns were there.
# And no sheet name is guessed: the first sheet is `Sheet1` only for an account in English.
EMPTY = "\nIt is empty: the column names go in as its first row. It has one sheet, so give a range without a sheet's name, as in A:C."
_MOST_BYTES = 5_000_000
# No leading zero and at most 15 digits: a phone number, a postcode and a card number are texts, and a spreadsheet would round the last one.
_CELLS = re.compile(r"\$?[A-Za-z]{1,3}\$?\d*(?::\$?[A-Za-z]{0,3}\$?\d*)?|\d+:\d+")
_NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d{1,10})?")


def cell_value(value: str) -> str | int | float:
    """Sent as `RAW`, which stores what it is given: a number is a number, and a text that starts with `=` stays a text."""
    if not _NUMBER.fullmatch(value):
        return value
    return float(value) if "." in value else int(value)


def _path(spreadsheet_id: str, cells: str = "") -> str:
    return f"/{spreadsheet_id}" + (f"/values/{quote(cells, safe='')}" if cells else "")


async def _about(sheets: Google, spreadsheet_id: str) -> tuple[str, list[str]]:
    found = await sheets.read(_path(spreadsheet_id), params={"fields": "properties.title,sheets.properties.title"})
    names = [str((sheet.get("properties") or {}).get("title")) for sheet in found.get("sheets") or []]
    return str((found.get("properties") or {}).get("title") or ""), names


def quoted_range(given: str, names: list[str]) -> str:
    """The range with its sheet's name in quotes, which Google wants around one with a space in it and a model leaves out."""
    if given in names:
        return _in_quotes(given)
    sheet, mark, cells = given.rpartition("!")
    return f"{_in_quotes(sheet)}!{cells}" if mark and not sheet.startswith("'") else given


def _in_quotes(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


async def _get(sheets: Google, args: GetValues, key: uuid.UUID) -> str:
    title, names = await _about(sheets, args.spreadsheet_id)
    if args.range and (wrong := no_such_sheet(args.range, names)):
        return f"Nothing was read: {wrong}"
    cells = quoted_range(args.range, names) if args.range else start_of(names)
    found = await sheets.read_large(_path(args.spreadsheet_id, cells), at_most=_MOST_BYTES)
    if found is None:
        return f"{_about_text(title, names)}\n\n{cells} holds too much to read at once: ask for fewer rows."
    return cells_text(title, names, cells, found)


def start_of(names: list[str]) -> str:
    return f"{_in_quotes(names[0])}!{_START}" if names else _START


def _about_text(title: str, names: list[str]) -> str:
    return f"Spreadsheet: {title}\nIts sheets: {', '.join(names)}"


def cells_text(title: str, names: list[str], cells: str, found: Mapping[str, Any]) -> str:
    where = str(found.get("range") or cells)
    first = re.search(r"!?\$?[A-Z]+\$?(\d+)(?::|$)", where.rsplit("!", 1)[-1])
    number = int(first[1]) if first else 1
    lines = [f"{number + n}: " + " | ".join(" ".join(str(cell).split()) for cell in row) for n, row in enumerate(found.get("values") or [])]
    return "\n".join([_about_text(title, names), "", f"Cells {where}, each line a row number and its cells:", *(lines or ["(empty)"])])


def no_such_sheet(cells: str, names: list[str]) -> str | None:
    """Google only says it cannot read such a range, so a model that guessed `Sheet1` asked for the same wrong write again."""
    sheet, mark, _ = cells.rpartition("!")
    asked = sheet if mark else cells
    if asked.startswith("'") and asked.endswith("'"):
        asked = asked[1:-1].replace("''", "'")
    if asked.casefold() in {name.casefold() for name in names} or (not mark and _CELLS.fullmatch(cells)):
        return None
    return f"this spreadsheet has no sheet named {asked!r}. Its sheets: {', '.join(names)}."


def which_sheet(cells: str, names: list[str]) -> str | None:
    """Why the write may not run: there is no such sheet, or Google would take the first one, which the card did not say."""
    if wrong := no_such_sheet(cells, names):
        return f"Nothing was done: {wrong}"
    if len(names) > 1 and "!" not in cells and cells not in names:
        return f"Nothing was done: say which sheet, as in {names[0]}!{cells}. The sheets are {', '.join(names)}."
    return None


async def _write(sheets: Google, args: AppendRows | UpdateRange, method: Literal["POST", "PUT"], ending: str, **params: str) -> dict[str, Any] | str:
    title, names = await _about(sheets, args.spreadsheet_id)
    if not same_words(args.title, title):
        return another("spreadsheet", args.title, title)
    if wrong := which_sheet(args.range, names):
        return wrong
    values = [[cell_value(cell) for cell in row] for row in args.rows]
    return await sheets.write(method, _path(args.spreadsheet_id, quoted_range(args.range, names)) + ending, params={"valueInputOption": "RAW", **params}, json={"values": values})


async def _append(sheets: Google, args: AppendRows, key: uuid.UUID) -> str:
    done = await _write(sheets, args, "POST", ":append", insertDataOption="INSERT_ROWS")
    if isinstance(done, str):
        return done
    return f"Added {len(args.rows)} row(s) to {args.title!r} at {(done.get('updates') or {}).get('updatedRange') or args.range}."


async def _update(sheets: Google, args: UpdateRange, key: uuid.UUID) -> str:
    done = await _write(sheets, args, "PUT", "")
    if isinstance(done, str):
        return done
    return f"Changed {done.get('updatedRange') or args.range} in {args.title!r}."


async def _create(drive: Google, args: CreateSpreadsheet, key: uuid.UUID) -> str:
    return made("spreadsheet", await create(drive, key, name=args.title, mime_type=SPREADSHEET)) + EMPTY


RUNNERS: dict[str, ToolRunner] = {
    "GSHEETS_GET_VALUES": runner(Google, BASE, _get),
    "GSHEETS_CREATE_SPREADSHEET": runner(Google, DRIVE, _create),
    "GSHEETS_APPEND_ROWS": runner(Google, BASE, _append),
    "GSHEETS_UPDATE_RANGE": runner(Google, BASE, _update),
}
