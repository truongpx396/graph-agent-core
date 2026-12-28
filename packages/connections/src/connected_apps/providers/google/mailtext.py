"""A Gmail API message's text and attachments. Pure. What a reader would not see in an HTML email (hidden, zero-size) is dropped: it is a way to write to
the model alone."""
import base64
import re
from collections.abc import Iterator, Mapping
from html.parser import HTMLParser
from typing import Any

_MAX_PARTS, _MAX_DEPTH = 200, 12  # a message is not trusted to be a sane tree
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})
_BLOCK = frozenset({"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "hr"})
_UNSEEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?![.\d])", re.IGNORECASE)


def header(message: Mapping[str, Any], name: str) -> str:
    """The first header of this name, on one line."""
    for found in (message.get("payload") or {}).get("headers") or []:
        if isinstance(found, Mapping) and str(found.get("name")).lower() == name.lower():
            return " ".join(str(found.get("value") or "").split())
    return ""


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._open: list[tuple[str, bool]] = []  # (tag, unseen from here)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK:
            self.out.append("\n")
        if tag in _VOID:
            return
        given = dict(attrs)
        unseen = tag in ("script", "style", "head", "title") or "hidden" in given or bool(_UNSEEN.search(given.get("style") or ""))
        self._open.append((tag, unseen or bool(self._open and self._open[-1][1])))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._open) - 1, -1, -1):  # close what was left open inside it too
            if self._open[index][0] == tag:
                del self._open[index:]
                break
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not (self._open and self._open[-1][1]):
            self.out.append(data)


def html_text(markup: str) -> str:
    reader = _Reader()
    reader.feed(markup)
    reader.close()
    lines = (" ".join(line.split()) for line in "".join(reader.out).splitlines())
    return "\n".join(line for line in lines if line)


def _parts(part: Mapping[str, Any], depth: int = 0) -> Iterator[Mapping[str, Any]]:
    yield part
    if depth < _MAX_DEPTH:
        for child in part.get("parts") or []:
            if isinstance(child, Mapping):
                yield from _parts(child, depth + 1)


def _text(part: Mapping[str, Any]) -> str:
    data = str((part.get("body") or {}).get("data") or "")
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except ValueError:
        return ""
    declared = next((str(h.get("value")) for h in part.get("headers") or [] if str(h.get("name")).lower() == "content-type"), "")
    charset = re.search(r"charset\s*=\s*\"?([\w.:-]+)", declared, re.IGNORECASE)
    try:
        return raw.decode(charset.group(1) if charset else "utf-8", errors="replace")
    except LookupError:  # a charset nobody knows
        return raw.decode("utf-8", errors="replace")


def read(message: Mapping[str, Any]) -> tuple[str, list[str]]:
    """The message's words (its plain text, else its HTML as text) and its attachments as "name (type, size)". An attachment is never fetched."""
    plain, markup, files = [], [], []
    for index, part in enumerate(_parts(message.get("payload") or {})):
        if index >= _MAX_PARTS:
            break
        kind = str(part.get("mimeType") or "")
        if part.get("filename"):
            files.append(f"{part['filename']} ({kind}, {(part.get('body') or {}).get('size', 0)} bytes)")
        elif kind == "text/plain":
            plain.append(_text(part))
        elif kind == "text/html":
            markup.append(html_text(_text(part)))
    words = "\n".join(one.strip() for one in plain if one.strip()) or "\n".join(one for one in markup if one)
    return words, files
