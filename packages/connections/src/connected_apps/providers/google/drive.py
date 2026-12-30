"""What runs the Google Drive tools (`catalog/googledrive.py`). How a file is made once: `files.py`."""
import uuid
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import Any
from urllib.parse import quote

from connected_apps.catalog.googledrive import (
    CreateFolder,
    CreateTextFile,
    GetFileText,
    Kind,
    SearchFiles,
    ShareFile,
)
from connected_apps.providers import oauth
from connected_apps.providers.api import another, runner, same_words
from connected_apps.providers.google.api import Google
from connected_apps.providers.google.files import (
    DOCUMENT,
    DRIVE,
    FILES,
    FOLDER,
    IN_SHARED_DRIVES,
    SHARED_DRIVES,
    SPREADSHEET,
    create,
    made,
)
from connected_apps.providers.types import ToolRunner

_PRESENTATION = "application/vnd.google-apps.presentation"
KINDS = {"document": DOCUMENT, "spreadsheet": SPREADSHEET, "presentation": _PRESENTATION, "pdf": "application/pdf", "folder": FOLDER}
_FAMILIES = {"picture": "image/", "video": "video/"}
_NAMES = {DOCUMENT: "Google Doc", SPREADSHEET: "Google Sheet", _PRESENTATION: "Google Slides", FOLDER: "folder", "application/pdf": "PDF"}
_EXPORTS = {DOCUMENT: "text/plain", SPREADSHEET: "text/csv", _PRESENTATION: "text/plain"}  # not Markdown: it carries each picture as text
_TEXT_TYPES = frozenset({"application/json", "application/xml", "application/x-yaml", "application/yaml", "application/sql"})
_ENDINGS = {".md": "text/markdown", ".csv": "text/csv"}
_MOST_BYTES = 1_000_000  # far more than a result keeps


def _path(file_id: str) -> str:
    return f"{FILES}/{quote(file_id, safe='')}"


def quoted(words: str) -> str:
    return "'" + words.replace("\\", "\\\\").replace("'", "\\'") + "'"


def of_kind(kind: Kind) -> str:
    """The search term for one kind of file. Google's MCP server takes the same one."""
    return f"mimeType contains '{_FAMILIES[kind]}'" if kind in _FAMILIES else f"mimeType = '{KINDS[kind]}'"


def type_of(file: dict[str, Any]) -> str:
    mime = str(file.get("mimeType") or "")
    return _NAMES.get(mime, mime or "unknown type")


async def _file(drive: Google, file_id: str, fields: str) -> dict[str, Any]:
    return await drive.read(_path(file_id), params={"fields": fields, **SHARED_DRIVES})


async def describe(drive: Google, file_id: str) -> dict[str, Any]:
    """What it is, before any of it is read."""
    return await _file(drive, file_id, "id,name,mimeType,size")


async def content(drive: Google, file_id: str, at_most: int) -> tuple[bytes, bool]:
    return await drive.download(_path(file_id), params={"alt": "media", **SHARED_DRIVES}, at_most=at_most)


def content_stream(drive: Google, file_id: str) -> AbstractAsyncContextManager[AsyncIterator[bytes]]:
    return drive.stream(_path(file_id), params={"alt": "media", **SHARED_DRIVES})


async def _search(drive: Google, args: SearchFiles, key: uuid.UUID) -> str:
    terms = ["trashed = false"]
    if args.query:  # the name on its own too: a file made a moment ago is found by its name before its text is indexed
        terms.append(f"(name contains {quoted(args.query)} or fullText contains {quoted(args.query)})")
    if args.kind:
        terms.append(of_kind(args.kind))
    if args.folder_id:
        terms.append(f"{quoted(args.folder_id)} in parents")
    params = {"q": " and ".join(terms), "pageSize": args.max_results or 10, **IN_SHARED_DRIVES,
              "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,owners(emailAddress))"}
    if not args.query:  # Google refuses an order beside words to match in the text, and gives the closest match first
        params["orderBy"] = "modifiedTime desc"
    found = await drive.read(FILES, params=params)
    files = found.get("files") or []
    if not files:
        return "No file matches."
    lines = [
        f"- id {f.get('id')} | {f.get('name')} | {type_of(f)} | changed {str(f.get('modifiedTime') or 'unknown')[:10]}"
        + "".join(f" | owner {owner.get('emailAddress')}" for owner in (f.get("owners") or [])[:1])
        for f in files
    ]
    more = ["More files match than are listed."] if found.get("nextPageToken") else []
    return "\n".join([f"{len(files)} file(s), {'closest match' if args.query else 'last changed'} first:", *lines, *more])


async def _text(drive: Google, args: GetFileText, key: uuid.UUID) -> str:
    file = await _file(drive, args.file_id, "id,name,mimeType")
    mime = str(file.get("mimeType") or "")
    about = f"Name: {file.get('name')}\nType: {type_of(file)}"
    if mime in _EXPORTS:
        words, cut = await drive.download(f"{_path(args.file_id)}/export", params={"mimeType": _EXPORTS[mime]}, at_most=_MOST_BYTES)
    elif mime.startswith("text/") or mime in _TEXT_TYPES:
        words, cut = await content(drive, args.file_id, _MOST_BYTES)
    else:
        return f"{about}\n\nIts text cannot be read here: only Google Docs, Sheets and Slides and plain text files can."
    if mime == SPREADSHEET:
        about += "\nThis is its first sheet only."
    if cut:
        about += "\nThis is only its beginning: the file is very long."
    return f"{about}\n\n{words.decode('utf-8-sig', errors='replace').strip() or '(no text)'}"


async def _create(drive: Google, key: uuid.UUID, args: CreateFolder | CreateTextFile, kind: str, mime_type: str, content: str | None = None) -> str:
    folder: dict[str, Any] = {}
    if args.parent_id and args.parent_name:
        folder = await _file(drive, args.parent_id, "id,name,mimeType,isAppAuthorized")
        if folder.get("mimeType") != FOLDER or not same_words(args.parent_name, str(folder.get("name") or "")):
            return another("folder" if folder.get("mimeType") == FOLDER else "file", args.parent_name, str(folder.get("name") or ""))
    try:
        file = await create(drive, key, name=args.name, mime_type=mime_type, parent=args.parent_id, content=content, content_type=mime_type)
    except oauth.ProviderError as exc:
        # Not documented either way: whether an app that may only touch its own files may add one to a folder the person made (quickstart, section 4).
        if folder and folder.get("isAppAuthorized") is False and exc.status in (403, 404):
            return (f"Nothing was done: Google did not let this app write in {folder.get('name')!r}, a folder it did not make. "
                    "It can use My Drive, or a folder made with gdrive_create_folder.")
        raise
    return made(kind, file)


async def _folder(drive: Google, args: CreateFolder, key: uuid.UUID) -> str:
    return await _create(drive, key, args, "folder", FOLDER)


def text_type(name: str) -> str:
    return next((mime for end, mime in _ENDINGS.items() if name.lower().endswith(end)), "text/plain")


async def _text_file(drive: Google, args: CreateTextFile, key: uuid.UUID) -> str:
    return await _create(drive, key, args, "file", text_type(args.name), args.content)


async def _share(drive: Google, args: ShareFile, key: uuid.UUID) -> str:
    file = await _file(drive, args.file_id, "id,name,isAppAuthorized,permissions(id,type,role,emailAddress)")
    name = str(file.get("name") or "")
    if not same_words(args.name, name):
        return another("file", args.name, name)
    if file.get("isAppAuthorized") is False:
        return f"Nothing was done: Google only lets this app share a file it made, and {name!r} is not one. The person can share it in Google Drive."
    # Looked at first, so a second delivery does not email them twice. Google lists nobody for a file on a shared drive: then it is simply given.
    now = next((p for p in file.get("permissions") or [] if p.get("type") == "user" and str(p.get("emailAddress")).lower() == args.email.lower()), None)
    if now and now.get("role") == "owner":
        return f"Nothing was done: {args.email} owns {name!r}."
    if now and now.get("role") == args.role:
        return f"{args.email} has access to {name!r} as {args.role}."
    if now:
        await drive.write("PATCH", f"{_path(args.file_id)}/permissions/{quote(str(now['id']), safe='')}", params=SHARED_DRIVES, json={"role": args.role})
        return f"{args.email} had access to {name!r} as {now.get('role')} and now has it as {args.role}. Google sends no email about a change."
    told = args.notify is not False
    await drive.write("POST", f"{_path(args.file_id)}/permissions", params={"sendNotificationEmail": "true" if told else "false", **SHARED_DRIVES},
                      json={"type": "user", "role": args.role, "emailAddress": args.email})
    return f"{args.email} has access to {name!r} as {args.role}." + (" Google emailed them the link." if told else "")


RUNNERS: dict[str, ToolRunner] = {
    "GDRIVE_SEARCH_FILES": runner(Google, DRIVE, _search),
    "GDRIVE_GET_FILE_TEXT": runner(Google, DRIVE, _text),
    "GDRIVE_CREATE_FOLDER": runner(Google, DRIVE, _folder),
    "GDRIVE_CREATE_TEXT_FILE": runner(Google, DRIVE, _text_file),
    "GDRIVE_SHARE_FILE": runner(Google, DRIVE, _share),
}
