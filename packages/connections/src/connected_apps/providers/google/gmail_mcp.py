"""The Gmail tools over Google's MCP server (`catalog/gmail.py` is what they are; `gmail.py` runs them over the REST API).

**Sending and replying are not here.** For mail to anyone else Google asks the person to confirm in a question of its own, which this app cannot show yet
(`mcp.py`), so those two stay on the REST API. Google closes that to agents on 2027-02-01 (research.md R16).

**A second delivery of one draft.** The server takes no header, so `gmail.py`'s mark cannot be left. The newest drafts are read instead, and one with the
same people, subject and words is the draft.
"""
import html
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from connected_apps.catalog.gmail import (
    AddLabel,
    CreateDraft,
    GetMessage,
    SearchMessages,
)
from connected_apps.providers.api import another, same_words
from connected_apps.providers.google.mailtext import html_text
from connected_apps.providers.google.mcp import Mcp, runner
from connected_apps.providers.types import ToolRunner

SERVER = "https://gmailmcp.googleapis.com/mcp/v1"
_LOOK_BACK = 20
_DRAFTED = "The draft is in Gmail. It has not been sent."


def _line(value: object) -> str:
    return " ".join(str(value or "").split())


def _received(message: Mapping[str, Any]) -> str:
    date = _line(message.get("date"))  # RFC 3339, in UTC
    return f"{date[:16].replace('T', ' ')} UTC" if len(date) >= 16 else "unknown date"


def _person(message: Mapping[str, Any], address: object) -> str:
    """`Lan <lan@example.com>`, as the header had it: the server gives the names apart from the addresses."""
    names = {str(one.get("emailAddress")): _line(one.get("displayName")) for one in message.get("addressDisplayNames") or []}
    name = names.get(str(address))
    return f"{name} <{_line(address)}>" if name else _line(address)


def _people(message: Mapping[str, Any], field: str) -> str:
    return ", ".join(_person(message, address) for address in message.get(field) or [])


def _left_out(found: Mapping[str, Any]) -> list[str]:
    counts = (found.get("omittedContent") or {}).get("omittedReasonCounts") or []
    total = sum(int(one.get("omittedCount") or 0) for one in counts)
    return [f"Google left out {total} more that it holds to be unsafe or protected."] if total else []


async def _search(gmail: Mcp, args: SearchMessages, key: uuid.UUID) -> str:
    """The server finds conversations, not emails, and does not say which email of one matched."""
    found = await gmail.look("search_threads", query=args.query, pageSize=args.max_results or 10)
    lines: list[str] = []
    threads = found.get("threads") or []
    for thread in threads:
        messages = sorted(thread.get("messages") or [], key=lambda m: str(m.get("date") or ""), reverse=True)
        count = int(thread.get("messageCount") or len(messages))
        if count > 1:
            shown = "" if count <= len(messages) else f", {len(messages)} of them listed"
            lines.append(f"A conversation of {count} emails{shown}, at least one of which matches:")
        indent = "  " if count > 1 else ""
        lines += [
            f"{indent}- id {m.get('id')} | {_received(m)} | from {_person(m, m.get('sender'))} | {_line(m.get('subject')) or '(no subject)'} | {html.unescape(_line(m.get('snippet')))}"
            for m in messages
        ]
    if not lines:
        return "\n".join(["No email matches.", *_left_out(found)])
    more = ["More emails match than are listed."] if found.get("nextPageToken") else []
    return "\n".join([f"{len(threads)} conversation(s) with an email that matches:", *lines, *more, *_left_out(found)])


async def _get(gmail: Mcp, args: GetMessage, key: uuid.UUID) -> str:
    # With the HTML: whether the plain text of an HTML-only email leaves out what a reader would not see is not documented.
    message = await gmail.look("get_message", messageId=args.message_id, messageFormat="FULL_CONTENT")
    words = html_text(str(message.get("htmlBody") or "")) or str(message.get("plaintextBody") or "").strip()
    people = (("From", _person(message, message.get("sender"))), ("To", _people(message, "toRecipients")), ("Cc", _people(message, "ccRecipients")),
              ("Subject", _line(message.get("subject"))))
    lines = [f"Id: {message.get('id')}", f"Date: {_received(message)}", *(f"{name}: {value}" for name, value in people if value)]
    files = [f"{_line(one.get('filename')) or '(no name)'} ({one.get('mimeType')})" for one in message.get("attachments") or []]
    if files:
        lines.append(f"Attachments (not opened): {'; '.join(files)}")
    return "\n".join([*lines, "", words or "(no text)"])


def _addresses(given: Iterable[object] | None) -> set[str]:
    return {str(address).casefold() for address in given or []}


def _is_draft(draft: Mapping[str, Any], args: CreateDraft) -> bool:
    if _addresses(draft.get("toRecipients")) != _addresses(args.to) or _addresses(draft.get("ccRecipients")) != _addresses(args.cc):
        return False
    words, body = _line(draft.get("plaintextBody")), _line(args.body)
    # In a reply Google puts the email it answers around the words.
    return same_words(args.subject, str(draft.get("subject") or "")) and (body in words if args.reply_to_message_id else body == words)


async def _draft(gmail: Mcp, args: CreateDraft, key: uuid.UUID) -> str:
    newest = await gmail.look("list_drafts", pageSize=_LOOK_BACK, view="DRAFT_VIEW_FULL")
    if any(_is_draft(draft, args) for draft in newest.get("drafts") or []):
        return _DRAFTED
    await gmail.change("create_draft", to=args.to, cc=args.cc or None, subject=" ".join(args.subject.split()), body=args.body,
                       replyToMessageId=args.reply_to_message_id)
    return _DRAFTED


async def _label(gmail: Mcp, args: AddLabel, key: uuid.UUID) -> str:
    message = await gmail.look("get_message", messageId=args.message_id, messageFormat="MINIMAL")
    subject = _line(message.get("subject"))
    if not same_words(args.subject, subject):
        return another("email", args.subject, subject)
    name = " ".join(args.label.split())
    label = next((one for one in (await gmail.look("list_labels")).get("labels") or [] if same_words(name, str(one.get("name")))), None)
    # A system label moves the email (TRASH deletes it, SPAM reports it), which is not what the card said. One that does not say it is the person's is not used.
    if label is not None and label.get("labelType") != "USER":
        return f"Nothing was done: {name!r} is one of Gmail's own labels, and this tool only uses the person's."
    # Left to itself the server also makes the labels above `a/b`, which the card did not say.
    label = label or await gmail.change("create_label", displayName=name, autoCreateParentLabels=False)
    await gmail.change("label_message", messageId=args.message_id, labelIds=[label.get("labelId")])
    return f"Labelled {subject or '(no subject)'!r} as {label.get('name') or name!r}."


RUNNERS: dict[str, ToolRunner] = {
    "GMAIL_SEARCH_MESSAGES": runner("Gmail", SERVER, _search),
    "GMAIL_GET_MESSAGE": runner("Gmail", SERVER, _get),
    "GMAIL_CREATE_DRAFT": runner("Gmail", SERVER, _draft),
    "GMAIL_ADD_LABEL": runner("Gmail", SERVER, _label),
}
