"""A catalog message as a mail source hands it over: the Gmail API's `users.messages.get?format=full` JSON (what `app/adapters/outbound/gmail/mime.py` parses).

The replay sends every message through the real parser rather than building a `MailMessage` by hand, so a case tests what a real mailbox would hand the watcher: the
headers as written, the body in its charset, an HTML part and its hidden elements, the attachments by name.
"""
from __future__ import annotations

import base64
import hashlib
from datetime import datetime
from email.utils import format_datetime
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
