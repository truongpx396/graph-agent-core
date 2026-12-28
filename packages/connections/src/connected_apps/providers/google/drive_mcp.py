"""The Google Drive tools over Google's MCP server (`drive.py` runs them over the REST API), and how Docs and Sheets make a file there.

**Sharing is not here**: Google always asks the person to confirm it, in a question this app cannot show yet (`mcp.py`).

A file still carries the call's key (`files.py`), so a second delivery finds the first one's.
"""
import uuid
from typing import Any

from connected_apps.catalog.googledrive import (
    CreateFolder,
    CreateTextFile,
    GetFileText,
    SearchFiles,
)
from connected_apps.providers import oauth
from connected_apps.providers.api import another, same_words
from connected_apps.providers.google.drive import KINDS, quoted, text_type, type_of
from connected_apps.providers.google.files import FOLDER, KEY, made
from connected_apps.providers.google.mcp import Mcp, runner
from connected_apps.providers.types import ToolRunner

SERVER = "https://drivemcp.googleapis.com/mcp/v1"


async def _files(drive: Mcp, query: str, size: int, order: str | None = None) -> dict[str, Any]:
    # Without the snippets: they are the file's own words, in a list that is read to choose a file.
    return await drive.look("search_files", query=query, pageSize=size, orderBy=order, excludeContentSnippets=True)


async def _about(drive: Mcp, file_id: str) -> dict[str, Any]:
    return await drive.look("get_file_metadata", fileId=file_id, excludeContentSnippets=True)


async def _search(drive: Mcp, args: SearchFiles, key: uuid.UUID) -> str:
    terms = ["trashed = false"]
    if args.query:
        terms.append(f"(title contains {quoted(args.query)} or fullText contains {quoted(args.query)})")
    if args.kind:
        terms.append(f"mimeType = '{KINDS[args.kind]}'")
    if args.folder_id:
        terms.append(f"parentId = {quoted(args.folder_id)}")
    found = await _files(drive, " and ".join(terms), args.max_results or 10, None if args.query else "modifiedTime desc")
    files = found.get("files") or []
    if not files:
        return "No file matches."
    lines = [
        f"- id {f.get('id')} | {f.get('title')} | {type_of(f)} | changed {str(f.get('modifiedTime') or 'unknown')[:10]}" + (f" | owner {f['owner']}" if f.get("owner") else "")
        for f in files
    ]
    more = ["More files match than are listed."] if found.get("nextPageToken") else []
    return "\n".join([f"{len(files)} file(s), {'closest match' if args.query else 'last changed'} first:", *lines, *more])


async def _text(drive: Mcp, args: GetFileText, key: uuid.UUID) -> str:
    file = await _about(drive, args.file_id)
    content = str((await drive.look("read_file_content", fileId=args.file_id)).get("fileContent") or "").strip()
    return f"Name: {file.get('title')}\nType: {type_of(file)}\n\n{content or '(no text, or a kind of file whose text cannot be read here)'}"


async def create(drive: Mcp, key: uuid.UUID, *, title: str, mime_type: str, parent: str | None = None, content: str | None = None, convert: bool = False) -> dict[str, Any]:
    """The file this call made: found by its key, or made now. `convert` turns text into a Google Doc."""
    if found := (await _files(drive, f"appProperties has {{ key = '{KEY}' and value = '{key}' }}", 1)).get("files"):
        file = found[0]
    else:
        file = await drive.change("create_file", title=title, contentMimeType=mime_type, parentId=parent, textContent=content,
                                  disableConversionToGoogleType=True if content is not None and not convert else None,
                                  addAppProperties=[{"name": KEY, "value": str(key)}])
    return {"id": file.get("id"), "name": file.get("title") or title, "webViewLink": file.get("viewUrl")}


async def _create(drive: Mcp, key: uuid.UUID, args: CreateFolder | CreateTextFile, kind: str, mime_type: str, content: str | None = None) -> str:
    if args.parent_id and args.parent_name:
        folder = await _about(drive, args.parent_id)
        name, is_folder = str(folder.get("title") or ""), folder.get("mimeType") == FOLDER
        if not is_folder or not same_words(args.parent_name, name):
            return another("folder" if is_folder else "file", args.parent_name, name)
    try:
        return made(kind, await create(drive, key, title=args.name, mime_type=mime_type, parent=args.parent_id, content=content))
    except oauth.ProviderError as exc:
        if args.parent_id and exc.status in (403, 404):
            return (f"Nothing was done: Google did not let this app write in {args.parent_name!r}. "
                    "It can use My Drive, or a folder made with gdrive_create_folder.")
        raise


async def _folder(drive: Mcp, args: CreateFolder, key: uuid.UUID) -> str:
    return await _create(drive, key, args, "folder", FOLDER)


async def _text_file(drive: Mcp, args: CreateTextFile, key: uuid.UUID) -> str:
    return await _create(drive, key, args, "file", text_type(args.name), args.content)


RUNNERS: dict[str, ToolRunner] = {
    "GDRIVE_SEARCH_FILES": runner("Google Drive", SERVER, _search),
    "GDRIVE_GET_FILE_TEXT": runner("Google Drive", SERVER, _text),
    "GDRIVE_CREATE_FOLDER": runner("Google Drive", SERVER, _folder),
    "GDRIVE_CREATE_TEXT_FILE": runner("Google Drive", SERVER, _text_file),
}
