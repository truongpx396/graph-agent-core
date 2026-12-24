"""Reading a bank's XML file: safely, and without caring which namespace version it is.

A payment file (pain.001) and a statement (camt.053) each come in several versions, every one with a namespace of its own, so an element is looked up by its local name. A bank file is not
trusted XML: `defusedxml` refuses a document type declaration, which is the way an XML file is made to expand into something else. It is the one place the app parses XML, because the
SAST rule that asks for `defusedxml` is satisfied here once and a `nosemgrep` comment on the standard library's parser is not (GitHub keeps an alert for a suppressed result on new code).
"""
from collections.abc import Iterator
from typing import Any

import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

Node = Any  # an XML element: defusedxml hands back the standard library's, whose module is the import the SAST rule flags, so it is not named here


class XmlRefusedError(ValueError):
    """The file declares a document type, which no bank file does."""


class XmlInvalidError(ValueError):
    """The file is not well-formed XML; the message is the parser's."""


def parse(raw: bytes) -> Node:
    try:
        return ET.fromstring(raw, forbid_dtd=True)
    except DefusedXmlException:
        raise XmlRefusedError("the file declares a document type: a bank file never does, and it is the way an XML file is made to expand into something else") from None
    except ET.ParseError as exc:
        raise XmlInvalidError(f"the file is not valid XML: {exc}") from None


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def first(node: Node | None, *path: str) -> Node | None:
    """The first element reached by these child names in order, or None."""
    current = node
    for name in path:
        current = next((c for c in current if local(c.tag) == name), None) if current is not None else None
    return current


def children(node: Node | None, name: str) -> list[Node]:
    return [c for c in node if local(c.tag) == name] if node is not None else []


def descendants(node: Node | None, name: str) -> Iterator[Node]:
    if node is not None:
        yield from (e for e in node.iter() if local(e.tag) == name)


def text(node: Node | None) -> str:
    return str(node.text or "").strip() if node is not None else ""
