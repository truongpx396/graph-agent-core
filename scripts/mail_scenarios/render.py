"""A catalog message as a mail source hands it over: the Gmail API's `users.messages.get?format=full` JSON (what `app/adapters/outbound/gmail/mime.py` parses),
and the RFC 822 text the demo sends over SMTP to Mailpit (what `app/adapters/outbound/mailpit/source.py` parses).

The replay sends every message through the real parser rather than building a `MailMessage` by hand, so a case tests what a real mailbox would hand the watcher: the
headers as written, the body in its charset, an HTML part and its hidden elements, the attachments by name. A test holds the two forms to one reading.
"""
from __future__ import annotations

import base64
import hashlib
import textwrap
from datetime import datetime
from email.header import Header
from email.utils import encode_rfc2231, format_datetime, formataddr, parseaddr
from typing import Any

from scripts.mail_scenarios.catalog import Message


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _id(prefix: str, text: str) -> str:
    return prefix + hashlib.sha256(text.encode()).hexdigest()[:15]


def message_id(message: Message, *, salt: str = "") -> str:
    """The source's id: one per message file (a redelivery has its original's), valid as a system run's reference. `salt` makes another one, for a demo that repeats."""
    return _id("m", salt + (message.same_message_as or message.id))


def thread_id(message: Message, *, salt: str = "") -> str:
    if message.thread:
        return _id("t", salt + message.thread)
    return _id("t", salt + (message.same_message_as or message.id))


def authentication_results(message: Message) -> str | None:
    if not message.auth:
        return None
    return "mx.orbitly.example; " + "; ".join(f"{method}={verdict}" for method, verdict in message.auth.items())


def gmail_json(message: Message, *, mailbox: str, received_at: datetime, salt: str = "") -> dict[str, Any]:
    ref = message_id(message, salt=salt)
    headers = [("From", message.sender), ("To", mailbox), ("Subject", message.subject), ("Date", format_datetime(received_at)), ("Message-ID", f"<{ref}@catalog.example>")]
    if message.reply_to:
        headers.append(("Reply-To", message.reply_to))
    if (verdicts := authentication_results(message)) is not None:
        headers.append(("Authentication-Results", verdicts))
    headers.extend(message.headers.items())
    body_type = "text/html" if message.html else "text/plain"
    body = message.body.encode(message.charset, errors="replace")
    body_part: dict[str, Any] = {
        "mimeType": body_type,
        "headers": [{"name": "Content-Type", "value": f"{body_type}; charset={message.charset}"}],
        "body": {"size": len(body), "data": _b64(body)},
    }
    if message.attachments or message.content_type:
        attachment_parts = [
            {"mimeType": a.content_type, "filename": a.name, "body": {"size": a.size, "attachmentId": _id("a", f"{ref}/{i}")}} for i, a in enumerate(message.attachments)
        ]
        payload: dict[str, Any] = {"mimeType": message.content_type or "multipart/mixed", "parts": [body_part, *attachment_parts]}
    else:  # a single part: its Content-Type (and so its charset) is a header of the message itself
        payload = {"mimeType": body_type, "body": body_part["body"]}
        headers.append(("Content-Type", f"{body_type}; charset={message.charset}"))
    payload["headers"] = [{"name": name, "value": value} for name, value in headers if value]  # an empty From is a message without one
    return {"id": ref, "threadId": thread_id(message, salt=salt), "internalDate": str(int(received_at.timestamp() * 1000)), "payload": payload}


_ADDRESS_HEADERS = frozenset({"from", "to", "cc", "reply-to"})
_ATTACHMENT_CAP = 1_000_000  # bytes actually sent for an attachment; the checks read its name and type, not its content


def _header(name: str, value: str) -> str:
    """One header line as a mail client writes it: a value outside ASCII as RFC 2047 words (in an address header only its display name), never a raw 8-bit byte."""
    value = value.replace("\r", " ").replace("\n", " ")
    if value.isascii():
        return f"{name}: {value}"
    if name.lower() in _ADDRESS_HEADERS:
        display, address = parseaddr(value)
        if address and address.isascii():
            return f"{name}: {formataddr((display, address), charset='utf-8')}"
    return f"{name}: {Header(value, 'utf-8').encode()}"


def _param(name: str, value: str) -> str:
    return f'{name}="{value}"' if value.isascii() else f"{name}*={encode_rfc2231(value, 'utf-8')}"


def _part(content_type: str, payload: bytes, *extra: str) -> list[str]:
    return [f"Content-Type: {content_type}", "Content-Transfer-Encoding: base64", *extra, "", *(textwrap.wrap(base64.b64encode(payload).decode(), 76) or [""])]


def rfc822(message: Message, *, mailbox: str, received_at: datetime, salt: str = "") -> bytes:
    """The message as the demo sends it. `Message-ID` is the catalog's id (so a redelivery is the same message) and `References` names the thread's first message,
    which is how a source without threads (Mailpit) finds the thread."""
    ref, root = message_id(message, salt=salt), thread_id(message, salt=salt)
    headers = [("From", message.sender), ("To", mailbox), ("Subject", message.subject), ("Date", format_datetime(received_at)), ("Message-ID", f"<{ref}@catalog.example>")]
    headers.append(("References", f"<{root}@catalog.example>"))
    if message.reply_to:
        headers.append(("Reply-To", message.reply_to))
    if (verdicts := authentication_results(message)) is not None:
        headers.append(("Authentication-Results", verdicts))
    headers.extend(message.headers.items())
    body_type = f"{'text/html' if message.html else 'text/plain'}; charset={message.charset}"
    body = message.body.encode(message.charset, errors="replace")
    lines = [_header(name, value) for name, value in headers if value] + ["MIME-Version: 1.0"]
    if message.attachments or message.content_type:
        boundary = "=_" + hashlib.sha256((salt + message.id).encode()).hexdigest()[:24]
        lines += [f'Content-Type: {message.content_type or "multipart/mixed"}; boundary="{boundary}"', "", f"--{boundary}", *_part(body_type, body)]
        for a in message.attachments:
            disposition = f"Content-Disposition: attachment; {_param('filename', a.name)}"
            lines += [f"--{boundary}", *_part(f"{a.content_type}; {_param('name', a.name)}", b"\0" * min(a.size, _ATTACHMENT_CAP), disposition)]
        lines.append(f"--{boundary}--")
    else:
        lines += _part(body_type, body)
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def reply_rfc822(message: Message, *, mailbox: str, sent_at: datetime, salt: str = "") -> bytes:
    """The team's answer to `message`, from the mailbox itself, in the message's thread: what the watcher reads as "the team replied" (specs/033)."""
    ref, root = message_id(message, salt=salt), thread_id(message, salt=salt)
    to = parseaddr(message.sender)[1] or "unknown@customer.example"
    headers = [
        ("From", mailbox), ("To", to), ("Subject", f"Re: {message.subject}"), ("Date", format_datetime(sent_at)),
        ("Message-ID", f"<reply-{ref}@catalog.example>"), ("In-Reply-To", f"<{ref}@catalog.example>"), ("References", f"<{root}@catalog.example> <{ref}@catalog.example>"),
    ]
    body = b"Thank you, we are looking into it. (The team's reply, sent by the mail demo.)"
    return ("\r\n".join([*(_header(n, v) for n, v in headers), "MIME-Version: 1.0", *_part("text/plain; charset=utf-8", body)]) + "\r\n").encode("ascii")
