"""The Google Docs tools over Google's MCP servers (`docs.py` runs them over the REST API). A document is made by the Drive server.

Adding to a document that is shared makes Google ask the person first, which this app cannot show yet: the tool then says that nothing was done (`mcp.py`).
"""
import uuid
from typing import Any

from connected_apps.catalog.googledocs import AppendText, CreateDocument, GetText
from connected_apps.providers.api import another, same_words
from connected_apps.providers.google import drive_mcp
from connected_apps.providers.google.docs import added, document_text, inserted
from connected_apps.providers.google.files import DOCUMENT, made
from connected_apps.providers.google.mcp import Mcp, runner
from connected_apps.providers.types import ToolRunner

SERVER = "https://docsmcp.googleapis.com/mcp/v1"


async def _document(docs: Mcp, document_id: str) -> dict[str, Any]:
    found = await docs.look("read_doc", documentId=document_id)
    document = dict(found.get("content") or found)
    # Whether the server gives the tabs or only the first one's body is not documented.
    if "tabs" not in document:
        document["tabs"] = [{"documentTab": {"body": document.get("body")}}]
    return document


async def _get(docs: Mcp, args: GetText, key: uuid.UUID) -> str:
    return document_text(await _document(docs, args.document_id))


async def _create(drive: Mcp, args: CreateDocument, key: uuid.UUID) -> str:
    kind = "text/plain" if args.content else DOCUMENT
    return made("document", await drive_mcp.create(drive, key, title=args.title, mime_type=kind, content=args.content or None, convert=True))


async def _append(docs: Mcp, args: AppendText, key: uuid.UUID) -> str:
    title = str((await _document(docs, args.document_id)).get("title") or "")
    if not same_words(args.title, title):
        return another("document", args.title, title)
    await docs.change("update_doc", documentId=args.document_id, requests=[inserted(args.text)])
    return added(title)


RUNNERS: dict[str, ToolRunner] = {
    "GDOCS_GET_TEXT": runner("Google Docs", SERVER, _get),
    "GDOCS_CREATE_DOCUMENT": runner("Google Docs", drive_mcp.SERVER, _create),
    "GDOCS_APPEND_TEXT": runner("Google Docs", SERVER, _append),
}
