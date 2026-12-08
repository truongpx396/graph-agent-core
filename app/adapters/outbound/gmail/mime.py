"""A Gmail API message (`users.messages.get`, `format=full`) turned into the port's `MailMessage` (`app/ports/outbound/mail.py`). Pure: no I/O, so it is tested on the shapes
Google's reference documents (`payload.headers` as name/value pairs, nested `payload.parts`, `body.data` as base64url, an attachment's content behind `body.attachmentId`).

What it reads and what it deliberately does not:
- The sender and `Reply-To` as bare lower-case addresses. The sender's display name is read for one check (`display_name_mismatch`) and never stored: it is the easiest
  thing to forge.
- `Authentication-Results`: the first `spf=`, `dkim=` and `dmarc=` verdicts it states. A verdict it does not state is ABSENT, which the checks treat as unknown, never as a failure.
  The header's real text on a real account was not measured (specs/033 research); the reading is tolerant of case and of extra words.
- Text: every `text/plain` part, else the `text/html` parts reduced to their text (scripts and styles dropped). An HTML part's links (text and target) are kept for the
  link-mismatch check; a plain-text message has none. Text a reader cannot see (`display:none`, zero size, `hidden`) is dropped and the message says so (`hidden_text`): it is a
  way to write to the model alone (specs/034).
- Attachments by name, type and size only. Their content is never requested.
- Whether no person wrote it (`automatic`, RFC 3834 and the conventions around it). `List-Id` alone is not: a team inbox that is a group gets it on everything.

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


# What hides an element from a reader while its text stays in the source. Colour is NOT here: white text is how every email button is written, so it would drop a real
# "Pay now" and flag half of all marketing mail; the text it hides is then read like any other.
_HIDING_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all|(?<![-\w])font-size\s*:\s*0(?:\.0+)?(?:px|pt|em|rem|%)?\s*(?:;|$|!)|(?<![-\w])opacity\s*:\s*0(?:\.0+)?\s*(?:;|$|!)|"
    r"(?<![-\w])max-height\s*:\s*0(?:px)?\s*(?:;|$|!)",
    re.IGNORECASE,
)
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})


class _HtmlText(HTMLParser):
    """The text of an HTML part that a reader sees, and each visible link's text and target. Script and style content is dropped, and so is the text of an element a
    reader cannot see (`hidden_text` says some was). Open elements are a stack, closed by name: HTML in the wild leaves `<p>` and `<li>` open, so an end tag pops back to
    its own start tag and an end tag nothing opened is ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []
        self.links: list[Link] = []
        self.hidden_text = False
        self._open: list[tuple[str, bool]] = []  # (tag, hides what is inside it)
        self._hidden = 0  # open elements that hide
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID:
            if tag == "br" and not self._hidden:
                self.chunks.append("\n")
            return
        hides = tag in ("script", "style") or any(
            name == "hidden" or (name == "style" and value and _HIDING_STYLE.search(value)) for name, value in attrs
        )
        self._open.append((tag, hides))
        self._hidden += hides
        if tag == "a" and not self._hidden:
            self._href = next((value for name, value in attrs if name == "href" and value), None)
            self._anchor = []
        elif tag in ("p", "div", "tr", "li") and not self._hidden:
            self.chunks.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and not self._hidden:  # `<div/>` opens nothing
            self.chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if not any(open_tag == tag for open_tag, _ in self._open):
            return
        while self._open:
            open_tag, hides = self._open.pop()
            self._hidden -= hides
            if open_tag == "a":
                self._close_link()
            if open_tag == tag:
                break

    def _close_link(self) -> None:
        if self._href is not None and len(self.links) < _MAX_LINKS:
            self.links.append(Link(text=" ".join("".join(self._anchor).split()), href=self._href.strip()))
        self._href = None

    def handle_data(self, data: str) -> None:
        if self._hidden:
            if data.strip() and not any(tag in ("script", "style") for tag, _ in self._open):
                self.hidden_text = True
            return
        self.chunks.append(data)
        if self._href is not None:
            self._anchor.append(data)


def html_to_text(html: str) -> tuple[str, list[Link], bool]:
    """The visible text of an HTML part, its visible links, and whether any text was hidden from a reader."""
    parser = _HtmlText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - html.parser raises on some malformed input; what it read so far is kept
        logger.debug("mail_html_part_unreadable")  # never the content
    text = re.sub(r"[ \t]+", " ", "".join(parser.chunks))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip(), parser.links, parser.hidden_text


_AUTO_PRECEDENCE = frozenset({"auto_reply", "bulk", "junk"})
_DAEMONS = frozenset({"mailer-daemon", "postmaster"})


def automatic_reason(headers: Mapping[str, list[str]], *, content_type: str, sender: str) -> str | None:
    """Why no person wrote this message, as a closed word, or None. `headers` are keyed lower-case. RFC 3834's `Auto-Submitted` (any value but `no`), the older
    `Precedence` and `X-Autoreply`/`X-Autorespond` conventions, a delivery report (RFC 6522), or a bounce address as the sender."""
    auto_submitted = (headers.get("auto-submitted") or [""])[0].strip().lower()
    if auto_submitted and auto_submitted != "no":
        return "auto_submitted"
    if (headers.get("precedence") or [""])[0].strip().lower() in _AUTO_PRECEDENCE:
        return "precedence"
    if "x-autoreply" in headers or "x-autorespond" in headers:
        return "autoreply"
    if content_type.strip().lower().startswith("multipart/report"):
        return "report"
    if sender.split("@", 1)[0] in _DAEMONS:
        return "daemon"
    return None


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
    parsed = [html_to_text(h) for h in html]
    links = [link for _, found, _ in parsed for link in found][:_MAX_LINKS]
    text = "\n".join(t for t in plain if t).strip() or "\n".join(t for t, _, _ in parsed if t).strip()
    millis = message.get("internalDate")
    try:
        received = datetime.fromtimestamp(int(str(millis)) / 1000, UTC)
    except (TypeError, ValueError, OverflowError):
        received = datetime.fromtimestamp(0, UTC)
    sender_name, sender = sender_of((headers.get("from") or [""])[0])
    return MailMessage(
        message_id=str(message.get("id") or ""),
        thread_id=str(message.get("threadId") or ""),
        received_at=received,
        sender=sender,
        reply_to=_address((headers.get("reply-to") or [""])[0]) or None,
        subject=" ".join((headers.get("subject") or [""])[0].split()),
        text=text,
        links=tuple(links),
        attachments=tuple(attachments),
        auth=authentication_results(headers.get("authentication-results") or []),
        sender_name=sender_name,
        hidden_text=any(hidden for _, _, hidden in parsed),
        automatic=automatic_reason(headers, content_type=str(payload.get("mimeType") or ""), sender=sender),
    )


def sender_of(value: str) -> tuple[str, str]:
    """(display name, bare lower-case address) of a `From` header. The name is cut and collapsed: it is attacker-written, and only a check reads it."""
    name, _ = parseaddr(value or "")
    return " ".join(name.split())[:200], _address(value)
