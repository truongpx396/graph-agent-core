"""Google Drive: five tools (specs/038 data-model.md). What runs them is `providers/google/drive.py`.

Two scopes. `drive.readonly` finds and reads the person's files. `drive.file` makes files, and reaches only what this app made: the assistant cannot
change, delete or share a file the person already had. The full `drive` scope could, and is not asked for (research.md R9).
"""
from collections.abc import Mapping
from typing import Literal, Self

from pydantic import Field, model_validator

from connected_apps.catalog.fields import Args, Email, Prose, prose, rows, text
from connected_apps.catalog.gmail import IDENTITY_SCOPES
from connected_apps.catalog.googlefiles import (
    DRIVE_FILE,
    DRIVE_READONLY,
    FileId,
    inside,
)
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

Kind = Literal["document", "spreadsheet", "presentation", "pdf", "folder", "picture", "video"]
_CAN = {"reader": "read it", "commenter": "read it and comment", "writer": "change it"}


class SearchFiles(Args):
    query: str | None = Field(max_length=200, description="Words in the file's name or its text. Null for the files changed last")
    kind: Kind | None = Field(description="Null for any")
    folder_id: FileId | None = Field(description="Only what is directly in this folder. Null for everywhere")
    max_results: int | None = Field(ge=1, le=50, description="Null for 10")


class GetFileText(Args):
    file_id: FileId = Field(description="The file's id or link")


class _InFolder(Args):
    parent_id: FileId | None = Field(description="The folder to make it in, with parent_name. Null for both: My Drive")
    parent_name: str | None = Field(max_length=300, description="That folder's name as listed: the person approving sees it, and it is checked")

    @model_validator(mode="after")
    def _both(self) -> Self:
        if (self.parent_id is None) != (self.parent_name is None):
            raise ValueError("give both parent_id and parent_name, or neither")
        return self


class CreateFolder(_InFolder):
    name: str = Field(min_length=1, max_length=300)


class CreateTextFile(_InFolder):
    name: str = Field(min_length=1, max_length=300, description="With its ending: notes.txt, notes.md or data.csv")
    content: Prose = Field(min_length=1, max_length=100_000)


class ShareFile(Args):
    file_id: FileId = Field(description="The file's id")
    name: str = Field(max_length=300, description="The file's name as listed: the person approving sees it, and it is checked")
    email: Email = Field(description="One person")
    role: Literal["reader", "commenter", "writer"]
    notify: bool | None = Field(description="Whether Google emails them the link. Null for yes")


def _told(args: Mapping[str, object]) -> bool:
    return args.get("notify") is not False


def _can(args: Mapping[str, object]) -> str:
    return _CAN.get(text(args, "role"), text(args, "role"))


GOOGLE_DRIVE = AppDefinition(
    id="googledrive", name="Google Drive", category="Content & Files", logo="googledrive.svg", tool_prefix="GDRIVE_",
    description="Find and read your files, and make folders and text files, or share what was made here, once you approve.",
    method=OAuth2Method(provider="google", scopes=(*IDENTITY_SCOPES, DRIVE_FILE, DRIVE_READONLY)), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "GDRIVE_SEARCH_FILES", "Search files", "Find files and folders in the connected Google Drive. Lists each one's id, name, type, last change and owner.",
            "read_only", SearchFiles, frozenset({DRIVE_READONLY}),
        ),
        ToolDefinition(
            "GDRIVE_GET_FILE_TEXT", "Read a file's text",
            "Read the text of a Google Doc, Sheet (its first sheet) or Slides file, or of a plain text file. It cannot read a PDF, a picture or an Office file.",
            "read_only", GetFileText, frozenset({DRIVE_READONLY}),
        ),
        ToolDefinition(
            "GDRIVE_CREATE_FOLDER", "Create a folder", "Make a folder in the connected Google Drive.",
            "mutating", CreateFolder, frozenset({DRIVE_FILE}), idempotency="target_key",
            rows=lambda args: rows(("Folder", text(args, "name")), ("Inside", inside(args))),
            describe=lambda args, account: f"Make the folder {text(args, 'name')!r} inside {inside(args)} in {account}",
        ),
        ToolDefinition(
            "GDRIVE_CREATE_TEXT_FILE", "Create a text file", "Make a plain text file in the connected Google Drive. For a Google Doc, use gdocs_create_document.",
            "mutating", CreateTextFile, frozenset({DRIVE_FILE}), idempotency="target_key",
            rows=lambda args: rows(("File", text(args, "name")), ("Inside", inside(args)), ("Text", prose(args, "content"))),
            describe=lambda args, account: f"Make the file {text(args, 'name')!r} inside {inside(args)} in {account}: {prose(args, 'content')}",
        ),
        ToolDefinition(
            "GDRIVE_SHARE_FILE", "Share a file", "Give one person access to a file or folder made with these tools. Google does not let it share any other file.",
            "outward", ShareFile, frozenset({DRIVE_FILE}), idempotency="natural",
            rows=lambda args: rows(
                ("File", text(args, "name")), ("With", text(args, "email")), ("They can", _can(args)), ("Google emails them", "yes" if _told(args) else "no")),
            describe=lambda args, account: (
                f"Let {text(args, 'email')} {_can(args)}: {text(args, 'name')!r} in {account}" + (", and email them the link" if _told(args) else "")
            ),
        ),
    ),
)
