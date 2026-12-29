"""Files in Google Drive, for the three apps that make them (Drive, Sheets, Docs).

**A second delivery of one call.** Every file this module makes carries the call's key in `appProperties`, which only this app can read and Drive can search,
and it is looked for before a file is made (developers.google.com/workspace/drive/api/guides/properties, read 2026-12-27). A Google Doc and a spreadsheet are
made here too, not through their own APIs, which take no key. What is left open: a search that lags behind a file made a moment before.
"""
import json
import uuid
from typing import Any

from connected_apps.providers.google.api import Google

DRIVE = "https://www.googleapis.com"
FILES = "/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
DOCUMENT = "application/vnd.google-apps.document"
SPREADSHEET = "application/vnd.google-apps.spreadsheet"
SHARED_DRIVES = {"supportsAllDrives": "true"}  # without it a file on a shared drive is "not found"
IN_SHARED_DRIVES = {**SHARED_DRIVES, "includeItemsFromAllDrives": "true"}
KEY = "ca_call"
_FIELDS = "id,name,webViewLink"


async def create(drive: Google, key: uuid.UUID, *, name: str, mime_type: str, parent: str | None = None, content: str | None = None,
                 content_type: str = "text/plain") -> dict[str, Any]:
    """The file this call made: found by its key, or made now, in one request with its content. A `mime_type` that is a Google one has the content
    imported into it."""
    search = {"q": f"appProperties has {{ key='{KEY}' and value='{key}' }}", "pageSize": 1, "fields": f"files({_FIELDS})", **IN_SHARED_DRIVES}
    if found := (await drive.read(FILES, params=search)).get("files"):
        return dict(found[0])
    metadata: dict[str, Any] = {"name": name, "mimeType": mime_type, "appProperties": {KEY: str(key)}}
    if parent:
        metadata["parents"] = [parent]
    params = {"fields": _FIELDS, **SHARED_DRIVES}
    if content is None:
        return await drive.write("POST", FILES, params=params, json=metadata)
    edge = uuid.uuid4().hex
    body = (f"--{edge}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(metadata)}\r\n"
            f"--{edge}\r\nContent-Type: {content_type}; charset=UTF-8\r\n\r\n{content}\r\n--{edge}--\r\n")
    return await drive.write("POST", f"/upload{FILES}", params={**params, "uploadType": "multipart"}, content=body.encode(),
                             headers={"Content-Type": f"multipart/related; boundary={edge}"})


def made(kind: str, file: dict[str, Any]) -> str:
    link = f" {file['webViewLink']}" if file.get("webViewLink") else ""
    return f"Made the {kind} {file.get('name')!r} (id {file.get('id')}).{link}"
