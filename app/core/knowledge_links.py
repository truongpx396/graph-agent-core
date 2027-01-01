"""How knowledge pages lead to one another (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 227): a page's title in another page's lines, and words looked for in what pages say.

Pure, and no model: a link is the title itself, written there. Nothing is stored, so a renamed or a new page is linked at the next reading.
"""
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.core.knowledge_pages import plain

# A shorter title ("HR", "IT") is a word of too many sentences.
TITLE_MIN_CHARS = 4


class Titles:
    """Finds the titles of these pages in a text, as whole words in any capitals. Where one title is inside another ("Travel" in "Business travel"), the longer one counts."""

    def __init__(self, titles: Mapping[str, str]) -> None:
        self._page = {title.lower(): page_id for page_id, title in reversed(list(titles.items())) if len(title) >= TITLE_MIN_CHARS}
        longest_first = sorted(self._page, key=len, reverse=True)
        self._pattern = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, longest_first))})(?!\w)", re.IGNORECASE) if longest_first else None

    def found_in(self, text: str) -> list[tuple[str, str]]:
        """`(page id, the words as they stand in the text)`, in the text's order, a page once."""
        found: dict[str, str] = {}
        for match in self._pattern.finditer(text) if self._pattern else ():
            page_id = self._page.get(match[0].lower())
            if page_id is not None:
                found.setdefault(page_id, match[0])
        return list(found.items())


def mentions(lines: Sequence[dict[str, Any]], titles: Mapping[str, str]) -> dict[str, list[tuple[str, str]]]:
    """Which pages each line names, by fact id. A page is linked where it is first named and not again, as in an encyclopedia: a link at every mention hides the text."""
    finder, seen = Titles(titles), set[str]()
    found: dict[str, list[tuple[str, str]]] = {}
    for line in lines:
        new = [(page_id, words) for page_id, words in finder.found_in(str(line["statement"])) if page_id not in seen]
        seen.update(page_id for page_id, _ in new)
        found[str(line["fact_id"])] = new
    return found


@dataclass(frozen=True)
class Hit:
    page_id: str
    title: str
    lines: list[dict[str, Any]]  # those with the words, in the page's order


def looked_for(query: str, pages: Sequence[tuple[str, str, Sequence[dict[str, Any]]]]) -> list[Hit]:
    """The pages (id, title, lines) with a line that has every word, the title and the line's heading helping ("travel hotels" finds the hotel line of Business travel), but not without
    a word of its own: a title alone is what the list of pages is for. Without case and accents, and the start of a word is enough. Most lines first."""
    words = plain(query).split()
    if not words:
        return []
    hits = []
    for page_id, title, lines in pages:
        found = []
        for line in lines:
            own = f" {plain(str(line['statement']))}"
            around = f"{own} {plain(title)} {plain(str(line.get('section') or ''))}"
            if all(f" {w}" in around for w in words) and any(f" {w}" in own for w in words):
                found.append(line)
        if found:
            hits.append(Hit(page_id, title, found))
    return sorted(hits, key=lambda hit: -len(hit.lines))
