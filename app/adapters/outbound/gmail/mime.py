"""A Gmail API message (`users.messages.get`, `format=full`) turned into the port's `MailMessage` (`app/ports/outbound/mail.py`). Pure: no I/O, so it is tested on the shapes
Google's reference documents (`payload.headers` as name/value pairs, nested `payload.parts`, `body.data` as base64url, an attachment's content behind `body.attachmentId`).

What it reads and what it deliberately does not:
- The sender and `Reply-To` as bare lower-case addresses (a display name is the easiest thing to forge, so it is not kept).
- `Authentication-Results`: the first `spf=`, `dkim=` and `dmarc=` verdicts it states. A verdict it does not state is ABSENT, which the checks treat as unknown, never as a failure.
  The header's real text on a real account was not measured (specs/033 research); the reading is tolerant of case and of extra words.
- Text: every `text/plain` part, else the `text/html` parts reduced to their text (scripts and styles dropped). An HTML part's links (text and target) are kept for the
  link-mismatch check; a plain-text message has none.
- Attachments by name, type and size only. Their content is never requested.

A malformed message yields the fields it could read and empty ones for the rest: one bad message must not stop a pass, and a missing field is what the checks already treat as unknown.
"""
import base64
import logging
import re
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Any

from app.ports.outbound.mail import Attachment, Link, MailMessage

logger = logging.getLogger(__name__)

_MAX_PARTS = 200  # a message is not trusted to be a sane tree
_MAX_DEPTH = 12
_MAX_TEXT_BYTES = 1_000_000
_MAX_LINKS = 200

_VERDICT = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.IGNORECASE)


def _decode(data: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (ValueError, TypeError):
        return b""


def _headers(payload: Mapping[str, Any]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for header in payload.get("headers") or []:
        if isinstance(header, Mapping) and isinstance(header.get("name"), str):
            found.setdefault(header["name"].lower(), []).append(str(header.get("value") or ""))
    return found


def _address(value: str | None) -> str:
    if not value:
        return ""
    address = parseaddr(value)[1].strip().lower()
    return address if "@" in address else ""


def authentication_results(values: list[str]) -> dict[str, str]:
    """The first verdict stated for each of spf, dkim and dmarc, across the header's occurrences, lower-case."""
    verdicts: dict[str, str] = {}
    for value in values:
        for method, verdict in _VERDICT.findall(value):
            verdicts.setdefault(method.lower(), verdict.lower())
    return verdicts


def _charset(part_headers: dict[str, list[str]]) -> str:
    content_type = (part_headers.get("content-type") or [""])[0]
    match = re.search(r"charset\s*=\s*\"?([A-Za-z0-9_.:-]+)", content_type)
    return match.group(1) if match else "utf-8"


def _text_of(part: Mapping[str, Any]) -> str:
    data = (part.get("body") or {}).get("data")
    if not isinstance(data, str):
        return ""
    raw = _decode(data)[:_MAX_TEXT_BYTES]
    try:
        return raw.decode(_charset(_headers(part)), errors="replace")
    except LookupError:  # a charset name Python does not know
        return raw.decode("utf-8", errors="replace")


def _walk(part: Mapping[str, Any], depth: int = 0, seen: list[int] | None = None) -> Iterator[Mapping[str, Any]]:
    seen = seen if seen is not None else [0]
    if depth > _MAX_DEPTH or seen[0] >= _MAX_PARTS:
        return
    seen[0] += 1
    yield part
    for child in part.get("parts") or []:
        if isinstance(child, Mapping):
            yield from _walk(child, depth + 1, seen)


class _HtmlText(HTMLParser):
    """The text of an HTML part, and each link's visible text and target. Script and style content is dropped."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self.links: list[Link] = []
        self._skip = 0
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            self._href = next((value for name, value in attrs if name == "href" and value), None)
            self._anchor = []
        elif tag in ("br", "p", "div", "tr", "li"):
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag == "a" and self._href is not None:
            if len(self.links) < _MAX_LINKS:
                self.links.append(Link(text=" ".join("".join(self._anchor).split()), href=self._href.strip()))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.chunks.append(data)
        if self._href is not None:
            self._anchor.append(data)


def _html_to_text(html: str) -> tuple[str, list[Link]]:
    parser = _HtmlText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - html.parser raises on some malformed input; what it read so far is kept
        logger.debug("mail_html_part_unreadable")  # never the content
    text = re.sub(r"[ \t]+", " ", "".join(parser.chunks))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip(), parser.links


def parse_message(message: Mapping[str, Any]) -> MailMessage:
    """`message` is the JSON of `users.messages.get?format=full`."""
    raw_payload = message.get("payload")
    payload: Mapping[str, Any] = raw_payload if isinstance(raw_payload, Mapping) else {}
    headers = _headers(payload)
    plain: list[str] = []
    html: list[str] = []
    attachments: list[Attachment] = []
    for part in _walk(payload):
        mime = str(part.get("mimeType") or "").lower()
        name = str(part.get("filename") or "")
        raw_body = part.get("body")
        body: Mapping[str, Any] = raw_body if isinstance(raw_body, Mapping) else {}
        if name:
            attachments.append(Attachment(name=name, content_type=mime or "application/octet-stream", size=int(body.get("size") or 0)))
        elif mime == "text/plain":
            plain.append(_text_of(part))
        elif mime == "text/html":
            html.append(_text_of(part))
    links: list[Link] = []
    if html:
        parsed = [_html_to_text(h) for h in html]
        links = [link for _, found in parsed for link in found][:_MAX_LINKS]
    text = "\n".join(t for t in plain if t).strip() or "\n".join(t for t, _ in (parsed if html else []) if t).strip()
    millis = message.get("internalDate")
    try:
        received = datetime.fromtimestamp(int(str(millis)) / 1000, UTC)
    except (TypeError, ValueError, OverflowError):
        received = datetime.fromtimestamp(0, UTC)
    return MailMessage(
        message_id=str(message.get("id") or ""),
        thread_id=str(message.get("threadId") or ""),
        received_at=received,
        sender=_address((headers.get("from") or [""])[0]),
        reply_to=_address((headers.get("reply-to") or [""])[0]) or None,
        subject=" ".join((headers.get("subject") or [""])[0].split()),
        text=text,
        links=tuple(links),
        attachments=tuple(attachments),
        auth=authentication_results(headers.get("authentication-results") or []),
    )
