"""What runs the Gmail tools (`catalog/gmail.py`).

**A second delivery of one call.** The host already runs a call once. When a worker dies between sending and recording that it did, the call comes again
with the same key: a message this module writes carries the key in a header of its own, and it looks through the newest sent mail (or drafts) for that
key first. Not a `Message-ID`: the reports there are say Gmail replaces the one a client gives (research.md R8). What is left open: more than
`_LOOK_BACK` messages sent between the two deliveries.
"""
import asyncio
import base64
import html
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from connected_apps.catalog.gmail import (
    AddLabel,
    CreateDraft,
    GetMessage,
    ReplyToThread,
    SearchMessages,
    SendEmail,
)
from connected_apps.providers.google.api import Google, same_words
from connected_apps.providers.google.mailtext import header, read
from connected_apps.providers.types import ToolRunner

BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
KEY_HEADER = "X-Connected-Apps-Call"
_LOOK_BACK = 10
_AT_ONCE = 5
_REFERENCES = 10
# 998 is the longest line mail allows. The default (78) folds a long `References` id into an encoded word, which breaks the conversation.
_POLICY = SMTP.clone(max_line_length=998)


async def _headers(gmail: Google, ids: list[str], *names: str) -> list[dict[str, Any]]:
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(message_id: str) -> dict[str, Any]:
        async with gate:
            return await _message(gmail, message_id, *names)

    return list(await asyncio.gather(*(one(message_id) for message_id in ids)))


async def _message(gmail: Google, message_id: str, *names: str) -> dict[str, Any]:
    """The message's headers of these names, or with none of them the whole message."""
    params = [("format", "metadata"), *(("metadataHeaders", name) for name in names)] if names else [("format", "full")]
    return await gmail.read(f"/messages/{quote(message_id, safe='')}", params=params)


def _received(message: Mapping[str, Any]) -> str:
    try:
        return f"{datetime.fromtimestamp(int(message['internalDate']) / 1000, UTC):%Y-%m-%d %H:%M} UTC"
    except (KeyError, ValueError, OverflowError):
        return "unknown date"


async def _search(gmail: Google, args: SearchMessages, key: uuid.UUID) -> str:
    found = await gmail.read("/messages", params={"q": args.query, "maxResults": args.max_results or 10})
    messages = await _headers(gmail, [str(m["id"]) for m in found.get("messages") or []], "From", "Subject")
    if not messages:
        return "No email matches."
    lines = [
        f"- id {m.get('id')} | {_received(m)} | from {header(m, 'From')} | {header(m, 'Subject') or '(no subject)'} | {html.unescape(str(m.get('snippet') or ''))}"
        for m in messages
    ]
    more = ["More emails match than are listed."] if found.get("nextPageToken") else []
    return "\n".join([f"{len(messages)} email(s), newest first:", *lines, *more])


async def _get(gmail: Google, args: GetMessage, key: uuid.UUID) -> str:
    message = await _message(gmail, args.message_id)
    words, files = read(message)
    lines = [f"Id: {message.get('id')}", f"Date: {_received(message)}"]
    lines += [f"{name}: {value}" for name in ("From", "Reply-To", "To", "Cc", "Subject") if (value := header(message, name))]
    if files:
        lines.append(f"Attachments (not opened): {'; '.join(files)}")
    return "\n".join([*lines, "", words or "(no text)"])


async def _already(gmail: Google, label: str, key: uuid.UUID) -> str | None:
    newest = await gmail.read("/messages", params={"labelIds": label, "maxResults": _LOOK_BACK})
    messages = await _headers(gmail, [str(m["id"]) for m in newest.get("messages") or []], KEY_HEADER)
    return next((str(m.get("id")) for m in messages if header(m, KEY_HEADER) == str(key)), None)


async def _compose(gmail: Google, key: uuid.UUID, *, to: list[str], cc: list[str], subject: str | None, body: str,
                   answers: str | None = None) -> dict[str, Any]:
    """The Gmail API's message resource. `answers` is the id of the email it replies to: its conversation needs the thread id, the two reference
    headers and the same subject (developers.google.com/workspace/gmail/api/guides/threads)."""
    mail = EmailMessage(policy=_POLICY)
    resource: dict[str, Any] = {}
    if answers:
        original = await _message(gmail, answers, "Message-ID", "References", "Subject")
        resource["threadId"] = original.get("threadId")
        # The sender wrote these, so only what is shaped like a message id is copied.
        chain = re.findall(r"<[!-;=?-~]+>", f"{header(original, 'References')} {header(original, 'Message-ID')}")
        if chain:
            mail["In-Reply-To"], mail["References"] = chain[-1], " ".join(chain[-_REFERENCES:])
        if subject is None:
            subject = header(original, "Subject")
            subject = subject if subject.lower().startswith("re:") else f"Re: {subject}"
    mail["To"] = ", ".join(to)
    if cc:
        mail["Cc"] = ", ".join(cc)
    mail["Subject"] = " ".join((subject or "").split())
    mail[KEY_HEADER] = str(key)
    mail.set_content(body)
    return resource | {"raw": base64.urlsafe_b64encode(mail.as_bytes()).decode("ascii")}


async def _draft(gmail: Google, args: CreateDraft, key: uuid.UUID) -> str:
    if await _already(gmail, "DRAFT", key):
        return "The draft is in Gmail. It has not been sent."
    message = await _compose(gmail, key, to=args.to, cc=args.cc or [], subject=args.subject, body=args.body, answers=args.reply_to_message_id)
    await gmail.write("POST", "/drafts", json={"message": message})
    return "The draft is in Gmail. It has not been sent."


async def _deliver(gmail: Google, key: uuid.UUID, *, to: list[str], cc: list[str], subject: str | None, body: str, answers: str | None = None) -> str:
    everyone = ", ".join([*to, *cc])
    if found := await _already(gmail, "SENT", key):
        return f"Sent to {everyone} (message id {found})."
    message = await _compose(gmail, key, to=to, cc=cc, subject=subject, body=body, answers=answers)
    sent = await gmail.write("POST", "/messages/send", json=message)
    return f"Sent to {everyone} (message id {sent.get('id')})."


async def _send(gmail: Google, args: SendEmail, key: uuid.UUID) -> str:
    return await _deliver(gmail, key, to=args.to, cc=args.cc or [], subject=args.subject, body=args.body)


async def _reply(gmail: Google, args: ReplyToThread, key: uuid.UUID) -> str:
    return await _deliver(gmail, key, to=args.to, cc=args.cc or [], subject=None, body=args.body, answers=args.message_id)


async def _label(gmail: Google, args: AddLabel, key: uuid.UUID) -> str:
    message = await _message(gmail, args.message_id, "Subject")
    subject = header(message, "Subject")
    if not same_words(args.subject, subject):
        return f"Nothing was done: the email with that id is {subject or '(no subject)'!r}, not {args.subject!r}. Search again and use the id beside the right one."
    name = " ".join(args.label.split())
    labels = [label for label in (await gmail.read("/labels")).get("labels") or [] if same_words(name, str(label.get("name")))]
    # Gmail moves an email by labelling it: TRASH deletes it, SPAM reports it. Neither is what the card said.
    if any(label.get("type") == "system" for label in labels):
        return f"Nothing was done: {name!r} is one of Gmail's own labels, and this tool only uses the person's."
    label = labels[0] if labels else await gmail.write("POST", "/labels", json={"name": name})
    await gmail.write("POST", f"/messages/{quote(args.message_id, safe='')}/modify", json={"addLabelIds": [label["id"]]})
    return f"Labelled {subject or '(no subject)'!r} as {label.get('name', name)!r}."


def _runner(work: Any) -> ToolRunner:
    async def run(credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
        return str(await work(Google(BASE, credential, transport, timeout), args, key))

    return run


RUNNERS: dict[str, ToolRunner] = {
    "GMAIL_SEARCH_MESSAGES": _runner(_search),
    "GMAIL_GET_MESSAGE": _runner(_get),
    "GMAIL_CREATE_DRAFT": _runner(_draft),
    "GMAIL_SEND_EMAIL": _runner(_send),
    "GMAIL_REPLY_TO_THREAD": _runner(_reply),
    "GMAIL_ADD_LABEL": _runner(_label),
}
