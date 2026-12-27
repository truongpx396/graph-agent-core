"""Gmail: six tools (specs/038 data-model.md). What runs them is `providers/google/gmail.py`.

One scope, `gmail.modify`: labelling a message needs it (`gmail.labels` only manages the labels themselves), and it covers the other five tools, so
asking for the narrower ones beside it would ask for nothing more (research.md R9). It cannot delete a message for good.
"""
from collections.abc import Mapping

from pydantic import Field

from connected_apps.catalog.fields import Args, Email, Prose, people, prose, rows, text
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

MODIFY = "https://www.googleapis.com/auth/gmail.modify"
# Who the account is: the id token's `sub` and `email`. Written as Google returns them, so what was granted compares equal to what was asked.
IDENTITY_SCOPES = ("openid", "https://www.googleapis.com/auth/userinfo.email")
_NEEDS = frozenset({MODIFY})


class SearchMessages(Args):
    query: str = Field(max_length=500, description="Gmail search words, e.g. `from:lan@example.com is:unread newer_than:7d`")
    max_results: int | None = Field(ge=1, le=25, description="Null for 10")


class GetMessage(Args):
    message_id: str = Field(min_length=1, max_length=100, description="The id gmail_search_messages gave for the email")


class SendEmail(Args):
    to: list[Email] = Field(min_length=1, max_length=20, description="Plain email addresses")
    cc: list[Email] | None = Field(max_length=20, description="Null for nobody")
    subject: str = Field(max_length=300)
    body: Prose = Field(min_length=1, max_length=20_000, description="The whole message, as plain text")


class CreateDraft(SendEmail):
    reply_to_message_id: str | None = Field(max_length=100, description="The id of the email this answers, to keep it in that conversation. Null for a new email")


class ReplyToThread(Args):
    message_id: str = Field(min_length=1, max_length=100, description="The id of the email to answer")
    to: list[Email] = Field(min_length=1, max_length=20, description="Who gets the reply: normally the sender, and the others only to reply to all")
    cc: list[Email] | None = Field(max_length=20, description="Null for nobody")
    body: Prose = Field(min_length=1, max_length=20_000, description="The whole reply, as plain text")


class AddLabel(Args):
    message_id: str = Field(min_length=1, max_length=100)
    subject: str = Field(max_length=1000, description="That email's subject as it was listed: the person approving sees it, and it is checked")
    label: str = Field(min_length=1, max_length=100, description="One of the person's own labels; it is created if they have none by this name")


def _mail(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return rows(("To", people(args, "to")), ("Cc", people(args, "cc")), ("Subject", text(args, "subject")), ("Message", prose(args, "body")))


def _to(args: Mapping[str, object]) -> str:
    everyone = ", ".join(part for part in (people(args, "to"), people(args, "cc")) if part)
    return everyone or "nobody"


GMAIL = AppDefinition(
    id="gmail", name="Gmail", category="Communication", logo="gmail.svg", tool_prefix="GMAIL_",
    description="Search and read your email, and draft, send, reply and label once you approve.",
    method=OAuth2Method(provider="google", scopes=(*IDENTITY_SCOPES, MODIFY)), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "GMAIL_SEARCH_MESSAGES", "Search emails",
            "Search the connected Gmail mailbox. Lists each email's id, date, sender, subject and first words, newest first.",
            "read_only", SearchMessages, _NEEDS,
        ),
        ToolDefinition(
            "GMAIL_GET_MESSAGE", "Read an email", "Read one email in full: who it is from and to, its text and the names of its attachments.",
            "read_only", GetMessage, _NEEDS,
        ),
        ToolDefinition(
            "GMAIL_CREATE_DRAFT", "Create a draft", "Write a draft in the connected mailbox. Nothing is sent: the person finishes and sends it in Gmail.",
            "mutating", CreateDraft, _NEEDS, idempotency="target_key", rows=_mail,
            describe=lambda args, account: f"Write a draft to {_to(args)} in {account}: {text(args, 'subject')!r}. {prose(args, 'body')}",
        ),
        ToolDefinition(
            "GMAIL_SEND_EMAIL", "Send an email", "Send a new email from the connected mailbox. To answer an email, use gmail_reply_to_thread.",
            "outward", SendEmail, _NEEDS, idempotency="target_key", rows=_mail,
            describe=lambda args, account: f"Send an email from {account} to {_to(args)}: {text(args, 'subject')!r}. {prose(args, 'body')}",
        ),
        ToolDefinition(
            "GMAIL_REPLY_TO_THREAD", "Reply to an email", "Answer an email in its own conversation, from the connected mailbox. Read the email first.",
            "outward", ReplyToThread, _NEEDS, idempotency="target_key", rows=_mail,
            describe=lambda args, account: f"Reply from {account} to {_to(args)}: {prose(args, 'body')}",
        ),
        ToolDefinition(
            "GMAIL_ADD_LABEL", "Label an email", "Put one of the person's own labels on an email. It does not move, archive or delete the email.",
            "mutating", AddLabel, _NEEDS, idempotency="natural",
            rows=lambda args: rows(("Label", text(args, "label")), ("Email", text(args, "subject"))),
            describe=lambda args, account: f"Label the email {text(args, 'subject')!r} as {text(args, 'label')!r} in {account}",
        ),
    ),
)
