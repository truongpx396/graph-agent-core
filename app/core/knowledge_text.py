"""A document's text as something to read: headings, paragraphs, lists and tables again, out of the numbered sentences it is kept as (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 226).

Pure. The viewer draws these blocks, and a page's line takes its section from the heading above its quote: one reading of what a heading is, and no model in it.
"""
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.core.knowledge_pages import TITLE_MAX_CHARS, clean_title

BlockKind = Literal["heading", "text", "bullet", "number", "row"]

_HEADING = re.compile(r"(#{1,6})(?:\s+|$)")
_BULLET = re.compile(r"[-*•]\s+")
_NUMBER = re.compile(r"\d{1,3}[.)](?:\s|$)")
_PLAIN_HEADING_MAX_WORDS = 8


@dataclass
class Block:
    kind: BlockKind
    first: int  # the number of its first sentence
    sentences: list[str] = field(default_factory=list)  # without the heading's or the bullet's own marker; a table row keeps its bars, a numbered item its number
    level: int | None = None  # a heading's


def _looks_like_a_heading(line: str) -> bool:
    return line[:1].isupper() and len(line) <= TITLE_MAX_CHARS and len(line.split()) <= _PLAIN_HEADING_MAX_WORDS and line[-1] not in ".!?;,|"


def blocks_of(sentences: Sequence[str], starts: Collection[int] = ()) -> list[Block]:
    """`starts` are the sentences that begin a line of their own. A document kept before they were has none: its marked lines still show, and the rest runs on as one paragraph."""
    begins = set(starts)
    marked = any(_HEADING.match(s) for s in sentences)  # then a short line is only a short line
    blocks: list[Block] = []
    for i, sentence in enumerate(sentences):
        alone = i in begins and (i + 1 in begins or i + 1 == len(sentences))
        if begins and i not in begins and blocks and blocks[-1].kind != "row":
            blocks[-1].sentences.append(sentence)
        elif sentence.startswith("|"):
            blocks.append(Block("row", i, [sentence]))
        elif m := _HEADING.match(sentence):
            blocks.append(Block("heading", i, [sentence[m.end() :]], len(m[1])))
        elif m := _BULLET.match(sentence):
            blocks.append(Block("bullet", i, [sentence[m.end() :]]))
        elif _NUMBER.match(sentence):
            blocks.append(Block("number", i, [sentence]))
        elif alone and not marked and _looks_like_a_heading(sentence) and i + 1 < len(sentences) and not _looks_like_a_heading(sentences[i + 1]):
            blocks.append(Block("heading", i, [sentence], 2 if blocks else 1))
        elif begins or not blocks or blocks[-1].kind != "text":
            blocks.append(Block("text", i, [sentence]))
        else:
            blocks[-1].sentences.append(sentence)
    return blocks


def section_of(blocks: Sequence[Block], sentence: int) -> str | None:
    """The heading this sentence stands under, in the document's own words. None under the document's title only, or under a heading a page may not say."""
    above = [b for n, b in enumerate(blocks) if b.kind == "heading" and b.first <= sentence and not (n == 0 and b.level == 1)]
    return clean_title(" ".join(above[-1].sentences)) or None if above else None


def quote_ends(quote: str, sentences: Sequence[str], first: int) -> int:
    """The last sentence of a quote that starts at `first`. A quote of a table names its heading row too, which stands elsewhere: the row itself is what is shown."""
    last, length = first, len(sentences[first])
    while "\n" not in quote and length < len(quote) and last + 1 < len(sentences):
        last += 1
        length += 1 + len(sentences[last])
    return last
