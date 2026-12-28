"""What runs the Google Docs tools (`catalog/googledocs.py`).

Adding text is exactly-once only through the host's own guard: Google offers no key for it (research.md R8).
"""
import uuid
from collections.abc import Iterator, Mapping
from typing import Any

from connected_apps.catalog.googledocs import AppendText, CreateDocument, GetText
from connected_apps.providers.api import another, runner, same_words
from connected_apps.providers.google.api import Google
from connected_apps.providers.google.files import DOCUMENT, DRIVE, create, made
from connected_apps.providers.types import ToolRunner

BASE = "https://docs.googleapis.com/v1/documents"
_MOST_BYTES = 20_000_000  # the structure around the text is many times its size


def _words(content: Any) -> Iterator[str]:
    """The text of a body or a table cell. What someone only suggested adding is left out: it is not in the document yet."""
    for part in content or []:
        for element in (part.get("paragraph") or {}).get("elements") or []:
            run = element.get("textRun") or {}
            if not run.get("suggestedInsertionIds"):
                yield str(run.get("content") or "")
        for row in (part.get("table") or {}).get("tableRows") or []:
            yield " | ".join(" ".join("".join(_words(cell.get("content"))).split()) for cell in row.get("tableCells") or []) + "\n"


def _tabs(tabs: Any) -> Iterator[tuple[str, str]]:
    for tab in tabs or []:
        body = (tab.get("documentTab") or {}).get("body") or {}
        yield str((tab.get("tabProperties") or {}).get("title") or ""), "".join(_words(body.get("content"))).strip()
        yield from _tabs(tab.get("childTabs"))


async def _get(docs: Google, args: GetText, key: uuid.UUID) -> str:
    found = await docs.read_large(f"/{args.document_id}", params={"includeTabsContent": "true"}, at_most=_MOST_BYTES)
    if found is None:
        return "This document is too long to read here."
    return document_text(found)


def document_text(found: Mapping[str, Any]) -> str:
    tabs = list(_tabs(found.get("tabs")))
    text = tabs[0][1] if len(tabs) == 1 else "\n\n".join(f"[Tab: {title}]\n{words}" for title, words in tabs)
    return f"Title: {found.get('title')}\n\n{text or '(no text)'}"


async def _create(drive: Google, args: CreateDocument, key: uuid.UUID) -> str:
    return made("document", await create(drive, key, name=args.title, mime_type=DOCUMENT, content=args.content))


async def _append(docs: Google, args: AppendText, key: uuid.UUID) -> str:
    title = str((await docs.read(f"/{args.document_id}", params={"fields": "title"})).get("title") or "")
    if not same_words(args.title, title):
        return another("document", args.title, title)
    await docs.write("POST", f"/{args.document_id}:batchUpdate", json={"requests": [inserted(args.text)]})
    return added(title)


def inserted(text: str) -> dict[str, Any]:
    # The end is just before the last line break, so without one of its own the text would run on from the last paragraph.
    return {"insertText": {"text": f"\n{text}", "endOfSegmentLocation": {}}}


def added(title: str) -> str:
    return f"Added the text to the end of {title!r}."


RUNNERS: dict[str, ToolRunner] = {
    "GDOCS_GET_TEXT": runner(Google, BASE, _get),
    "GDOCS_CREATE_DOCUMENT": runner(Google, DRIVE, _create),
    "GDOCS_APPEND_TEXT": runner(Google, BASE, _append),
}
