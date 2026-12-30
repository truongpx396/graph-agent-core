"""What the Drive, Sheets and Docs tools share: the scopes, and a file named the way a person names it, by its id or by its link."""
import re
from collections.abc import Mapping
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

from connected_apps.catalog.fields import text

DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"  # the files this app made or was handed: the only ones it can share or mark
DRIVE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
SPREADSHEETS = "https://www.googleapis.com/auth/spreadsheets"
DOCUMENTS = "https://www.googleapis.com/auth/documents"

_IN_LINK = re.compile(r"/(?:d|folders)/([A-Za-z0-9_-]{10,})|[?&]id=([A-Za-z0-9_-]{10,})")


def in_link(value: str) -> str:
    """The id inside a link, or what was given."""
    found = _IN_LINK.search(value)
    return str(found[1] or found[2]) if found else value


def _file_id(value: str) -> str:
    """A person pastes the link from their browser, so the id is taken out of one here and not left to the model."""
    file_id = in_link(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
        raise ValueError("must be a file's id, or its link from Google Drive, Docs or Sheets")
    return file_id


FileId = Annotated[str, StringConstraints(min_length=1, max_length=500, strip_whitespace=True), AfterValidator(_file_id)]


def inside(args: Mapping[str, object]) -> str:
    return text(args, "parent_name") or "My Drive"
