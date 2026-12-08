"""The `MailSource` port (`app/ports/outbound/mail.py`) over Mailpit, a local mail sink with a REST API, for the mail demo (specs/034). DEVELOPMENT ONLY:
`app/bootstrap.py` refuses it unless `ENVIRONMENT=dev`.

Read-only like the Gmail source: it lists and reads, and never deletes, moves or sends (the demo sends over SMTP and resets through its own command, not this port).
Measured against Mailpit v1.27 (2026-12-08): `/api/v1/messages` lists newest first, each with `ID`, `MessageID` (no angle brackets), `From.Address` and `Created`
(RFC 3339, milliseconds); `/api/v1/message/{ID}/raw` is the RFC 822 source; a second message with the same `Message-ID` is kept as a second copy.

How it stands in for Gmail:
- **The id is the `Message-ID`**, hashed to a valid reference. A second copy of one message (a redelivery, the demo's `REPEAT=1`) is then the same id, as Gmail's
  redelivery is, and the store keeps one row. A message with no `Message-ID` uses Mailpit's own id.
- **The cursor is the newest `Created` it listed.** The next listing starts AT it, not after it: the store's unique key absorbs the message on the boundary.
- **Threads** are the first id of `References`, else `In-Reply-To`, else the message's own `Message-ID`. **Sent** is the mail FROM the mailbox's own address,
  which is also left out of the inbox listing (Gmail's inbox does not hold the mailbox's sent mail).
- **When it was received** is the `Date` header, so the demo can backdate a message (`AGE=3d`); with none, Mailpit's `Created`. A sender sets `Date`, which is why
  this is a demo's source and not a mailbox's.

The text is read with the same helpers as Gmail's (`app/adapters/outbound/gmail/mime.py`): what a reader cannot see, automatic mail and the display name are read
the same way, so the demo shows what the watcher does with real mail.
"""
import email
import hashlib
import logging
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage, Message
from email.utils import parsedate_to_datetime
from typing import Any, cast

import httpx

from app.adapters.outbound.gmail.mime import (
    authentication_results,
    automatic_reason,
    html_to_text,
    sender_of,
)
from app.core import config
from app.ports.outbound.mail import (
    Attachment,
    Link,
    MailIds,
    MailMessage,
    MailNotConfiguredError,
    MailSourceError,
)

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(15.0, connect=3.0)
_PAGE = 200
_PAGE_CAP = 25  # 5,000 messages; Mailpit keeps 500 by default (MP_MAX_MESSAGES)
_MAX_PARTS = 200
_MAX_TEXT_BYTES = 1_000_000
_ANGLE = re.compile(r"<([^<>\s]+)>")


def ref_of(message_id_header: str, fallback: str) -> str:
    """The source's id for a message: its `Message-ID`, hashed (a valid system-run reference whatever the sender wrote), or Mailpit's own id when it has none."""
    found = message_id_header.strip().strip("<>").strip()
    return "mp" + hashlib.sha256(found.encode()).hexdigest()[:30] if found else fallback


def thread_of(headers: Mapping[str, list[str]]) -> str:
    """`headers` keyed lower-case. The conversation's first message id (`References` lists the thread oldest first), else the one replied to, else its own."""
    for name in ("references", "in-reply-to", "message-id"):
        found = _ANGLE.findall(" ".join(headers.get(name) or []))
        if found:
            return "mpt" + hashlib.sha256(found[0].encode()).hexdigest()[:30]
    return ""


def _headers(message: Message) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for name, raw in message.raw_items():  # not keys() + get_all(): a repeated header would be read twice
        try:
            value = str(message.policy.header_fetch_parse(name, raw))
        except Exception:  # noqa: BLE001 - a header the parser cannot decode (a broken address, a bad encoded-word) is kept as written
            value = " ".join(str(raw).split())
        found.setdefault(name.lower(), []).append(value)
    return found


def _text_of(part: Message) -> str:
    try:
        content = cast(EmailMessage, part).get_content()
        return content[:_MAX_TEXT_BYTES] if isinstance(content, str) else ""
    except (LookupError, ValueError, KeyError, AttributeError):  # an unknown charset or a broken encoding: the bytes as UTF-8
        raw = part.get_payload(decode=True)
        return raw[:_MAX_TEXT_BYTES].decode("utf-8", errors="replace") if isinstance(raw, bytes) else ""


def parse_rfc822(raw: bytes, *, ref: str, received_fallback: datetime) -> MailMessage:
    """A message's RFC 822 source as the port's `MailMessage`. A malformed message yields the fields it could read, as the Gmail parser does."""
    message = email.message_from_bytes(raw, policy=policy.default)
    headers = _headers(message)
    plain: list[str] = []
    html: list[str] = []
    attachments: list[Attachment] = []
    for count, part in enumerate(message.walk()):
        if count >= _MAX_PARTS:
            break
        if part.is_multipart():
            continue
        name = part.get_filename()
        content_type = part.get_content_type()
        if name or part.get_content_disposition() == "attachment":
            payload = part.get_payload(decode=True)
            attachments.append(Attachment(name=name or "unnamed", content_type=content_type, size=len(payload) if isinstance(payload, bytes) else 0))
        elif content_type == "text/plain":
            plain.append(_text_of(part))
        elif content_type == "text/html":
            html.append(_text_of(part))
    parsed = [html_to_text(h) for h in html]
    links: list[Link] = [link for _, found, _ in parsed for link in found]
    text = "\n".join(t for t in plain if t).strip() or "\n".join(t for t, _, _ in parsed if t).strip()
    sender_name, sender = sender_of((headers.get("from") or [""])[0])
    try:
        received = parsedate_to_datetime((headers.get("date") or [""])[0])
        received = received if received.tzinfo else received.replace(tzinfo=UTC)
    except (TypeError, ValueError, IndexError):
        received = received_fallback
    return MailMessage(
        message_id=ref,
        thread_id=thread_of(headers),
        received_at=received,
        sender=sender,
        reply_to=sender_of((headers.get("reply-to") or [""])[0])[1] or None,
        subject=" ".join((headers.get("subject") or [""])[0].split()),
        text=text,
        links=tuple(links[:200]),
        attachments=tuple(attachments),
        auth=authentication_results(headers.get("authentication-results") or []),
        sender_name=sender_name,
        hidden_text=any(hidden for _, _, hidden in parsed),
        automatic=automatic_reason(headers, content_type=message.get_content_type(), sender=sender),
    )


def _created(summary: Mapping[str, Any]) -> datetime:
    try:
        return datetime.fromisoformat(str(summary.get("Created") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.fromtimestamp(0, UTC)


def _from(summary: Mapping[str, Any]) -> str:
    sender = summary.get("From")
    return str(sender.get("Address") or "").strip().lower() if isinstance(sender, Mapping) else ""


class MailpitMailSource:
    """Looked up at call time (`MAILPIT_URL`, `MAIL_WATCH_MAILBOX`), like the Gmail source. `transport` is for tests."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._known: dict[str, tuple[str, datetime]] = {}  # ref -> (Mailpit id, Created) of the first copy seen, so `get` needs no listing

    def _client(self) -> httpx.AsyncClient:
        base = config.settings.mailpit_url.strip().rstrip("/")
        if not base:
            raise MailNotConfiguredError("MAILPIT_URL is not set.")
        return httpx.AsyncClient(base_url=base, timeout=_TIMEOUT, transport=self._transport)

    @staticmethod
    def _mailbox() -> str:
        return config.settings.mail_watch_mailbox.strip().lower()

    async def _get(self, http: httpx.AsyncClient, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            response = await http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise MailSourceError(f"Mailpit could not be reached ({type(exc).__name__}).") from exc
        if response.status_code != 404 and response.is_error:
            raise MailSourceError(f"Mailpit answered with status {response.status_code}.")
        return response

    async def _summaries(self, http: httpx.AsyncClient, *, since: datetime, query: str | None = None) -> list[dict[str, Any]]:
        """Message summaries received at or after `since`, newest first (Mailpit's order), paged until one is older."""
        found: list[dict[str, Any]] = []
        for page in range(_PAGE_CAP):
            params: dict[str, Any] = {"start": page * _PAGE, "limit": _PAGE}
            if query:
                params["query"] = query
            body = (await self._get(http, "/api/v1/search" if query else "/api/v1/messages", params)).json()
            batch = [m for m in body.get("messages") or [] if isinstance(m, dict)]
            for summary in batch:
                if _created(summary) < since:
                    return found
                found.append(summary)
            if len(batch) < _PAGE:
                break
        return found

    def _remember(self, summary: Mapping[str, Any]) -> str:
        ref = ref_of(str(summary.get("MessageID") or ""), str(summary.get("ID") or ""))
        seen = self._known.get(ref)
        if seen is None or _created(summary) < seen[1]:  # the first copy is the message; a later one is a redelivery
            self._known[ref] = (str(summary.get("ID") or ""), _created(summary))
        return ref

    async def list_new(self, cursor: str | None, *, since: datetime) -> MailIds:
        bound, resynced = since, False
        if cursor:
            try:
                bound = datetime.fromisoformat(cursor)
            except ValueError:
                resynced = True
        mailbox = self._mailbox()
        async with self._client() as http:
            summaries = await self._summaries(http, since=bound)
        ids: dict[str, None] = {}
        for summary in sorted(summaries, key=_created):
            if _from(summary) == mailbox:
                continue
            ids.setdefault(self._remember(summary), None)
        newest = max((_created(s) for s in summaries), default=bound)
        return MailIds(ids=tuple(ids), cursor=newest.isoformat(), resynced=resynced)

    async def get(self, message_id: str) -> MailMessage | None:
        async with self._client() as http:
            if message_id not in self._known:  # another process listed it: look it up once
                for summary in await self._summaries(http, since=datetime.fromtimestamp(0, UTC)):
                    self._remember(summary)
            known = self._known.get(message_id)
            if known is None:
                return None
            response = await self._get(http, f"/api/v1/message/{known[0]}/raw")
            if response.status_code == 404:
                return None
            return parse_rfc822(response.content, ref=message_id, received_fallback=known[1])

    async def sent_thread_ids(self, *, since: datetime) -> frozenset[str]:
        mailbox = self._mailbox()
        if not mailbox:
            return frozenset()
        threads: set[str] = set()
        async with self._client() as http:
            for summary in await self._summaries(http, since=since, query=f'from:"{mailbox}"'):
                if _from(summary) != mailbox:
                    continue
                response = await self._get(http, f"/api/v1/message/{summary.get('ID')}/headers")
                if response.status_code == 404:
                    continue
                headers = {str(k).lower(): [str(v) for v in values] for k, values in response.json().items() if isinstance(values, list)}
                if thread := thread_of(headers):
                    threads.add(thread)
        return frozenset(threads)
