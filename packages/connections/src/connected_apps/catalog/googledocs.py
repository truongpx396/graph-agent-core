"""Google Docs: three tools (specs/038 data-model.md). What runs them is `providers/google/docs.py`."""
from pydantic import Field

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.gmail import IDENTITY_SCOPES
from connected_apps.catalog.googlefiles import DOCUMENTS, DRIVE_FILE, FileId
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

_NEEDS = frozenset({DOCUMENTS})


class GetText(Args):
    document_id: FileId = Field(description="The document's id or link")


class CreateDocument(Args):
    title: str = Field(min_length=1, max_length=300)
    content: Prose | None = Field(max_length=50_000, description="The document's text, with no Markdown. Null for an empty one")


class AppendText(Args):
    document_id: FileId = Field(description="The document's id or link")
    title: str = Field(max_length=300, description="The document's title as it was read: the person approving sees it, and it is checked")
    text: Prose = Field(min_length=1, max_length=50_000, description="With no Markdown")


GOOGLE_DOCS = AppDefinition(
    id="googledocs", name="Google Docs", category="Content & Files", logo="googledocs.svg", tool_prefix="GDOCS_",
    description="Read your documents, and make one or add to one once you approve.",
    method=OAuth2Method(provider="google", scopes=(*IDENTITY_SCOPES, DOCUMENTS, DRIVE_FILE)), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition("GDOCS_GET_TEXT", "Read a document", "Read the title and the text of a Google Doc, all its tabs.", "read_only", GetText, _NEEDS),
        ToolDefinition(
            "GDOCS_CREATE_DOCUMENT", "Create a document", "Make a Google Doc with this text.",
            "mutating", CreateDocument, frozenset({DRIVE_FILE}), idempotency="target_key",
            rows=lambda args: rows(("Document", text(args, "title")), ("Text", prose(args, "content"))),
            describe=lambda args, account: f"Make the document {text(args, 'title')!r} in {account}. {prose(args, 'content')}",
        ),
        ToolDefinition(
            "GDOCS_APPEND_TEXT", "Add to a document", "Add text at the end of a Google Doc (of its first tab). Nothing already there is changed.",
            "mutating", AppendText, _NEEDS, idempotency="first_layer_only",
            rows=lambda args: rows(("Document", text(args, "title")), ("Text to add", prose(args, "text"))),
            describe=lambda args, account: f"Add to the end of {text(args, 'title')!r} in {account}: {prose(args, 'text')}",
        ),
    ),
)
