"""Knowledge pages: the pure half (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224). Which documents are read, which of a model's proposals may become a fact, what a new fact does to
a known one, and how a page is put together from its facts.

A model reads a document and proposes; nothing it says is taken on trust. It names sentences by number and code copies the words, so a quote cannot be invented. What is left is still only
a line on a review list: a knowledge editor decides, and nothing is on a page without them (constitution Principle VI, "Knowledge pages").
"""
import json
import re
import unicodedata
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from app.core.config import Settings
from app.core.moderation import looks_like_an_instruction
from app.core.scrubbing import scrub
from app.core.session_access import split_names
from app.ports.outbound.knowledge_pages import Fact, NewFact, Relation

STATEMENT_MAX_CHARS = 300
TITLE_MAX_CHARS = 80
QUOTE_MAX_SENTENCES = 3
SENTENCES_PER_CALL = 60
# What is read of one document, in sentences: about 100 pages. The rest is counted and shown as unread, never dropped in silence.
MAX_SENTENCES = 1_500
# A statement must share this much of its words with its quote and what surrounds it.
SUPPORTED = 0.6
PAGE_SOURCE = "page:"
# How many pages a turn is shown, beside its documents and never in their places (RETRIEVAL_AND_MODEL_PATTERNS.md 224).
PAGES_SHOWN = 2

# Fixed and arbitrary, like the one in app/ingestion/ingestor.py: it must never change once chosen.
_ID_NAMESPACE = uuid.UUID("7a5e0f5c-3f3b-4a43-9c39-0f6f0b7a2d11")


# --- which documents, and who may see a page ----------------------------------------------------------------------------------------------------------------------------------


def is_read(domains: Collection[str] | None, staff_domains: Collection[str], s: Settings) -> bool:
    """Whether a document with these tags is read for facts: some domain that reads it is one the operator named. None are named by default. An untagged document is read by every
    staff domain (docs/ACCESS_PATTERNS.md 171)."""
    named = split_names(s.knowledge_page_domains)
    return bool(named & set(domains if domains else staff_domains))


def may_see(domains: Collection[str] | None, openable: Collection[str], openable_staff: Collection[str]) -> bool:
    """Whether a person who may open these domains may read a page (or a document) with these tags: the same people whose assistants are answered from it."""
    return bool(set(domains) & set(openable)) if domains else bool(openable_staff)


# --- sentences ----------------------------------------------------------------------------------------------------------------------------------------------------------------

_BREAK = re.compile(r"(?<=[.!?…])[\"'”’)]*\s+(?=[\"'“‘(]?[^\W\d_a-z]|\d)")
# "e.g. the", "No. 5", "Mr. Lee": a full stop that ends no sentence.
_ABBREVIATION = re.compile(r"(?:\b(?:e\.g|i\.e|etc|vs|no|mr|mrs|ms|dr|st|approx|inc|ltd|co)|\b[A-Z])\.$", re.IGNORECASE)


def sentences_of(text: str) -> list[str]:
    """The document as numbered sentences. A line of its own (a heading, a bullet, a table row) is one; a wrapped paragraph is joined first, so a line break never cuts a sentence."""
    return sentences_and_starts(text)[0]


def sentences_and_starts(text: str) -> tuple[list[str], list[int]]:
    """The same, and which of them begin a line of their own: what the viewer needs to show paragraphs again."""
    found: list[tuple[str, bool]] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [" ".join(line.split()) for line in block.splitlines() if line.strip()]
        joined: list[str] = []
        own: list[bool] = []
        for line in lines:
            starts_its_own = bool(re.match(r"(?:[-*•|#]|\d+[.)]\s)", line))
            wraps = bool(joined) and not starts_its_own and not joined[-1].endswith((".", "!", "?", ":", "|")) and (line[:1].islower() or len(joined[-1]) > 60)
            if wraps:
                joined[-1] += f" {line}"
            else:
                # After a finished sentence a plain line goes on with the paragraph: a PDF breaks its lines anywhere.
                own.append(starts_its_own or not joined or not joined[-1].endswith((".", "!", "?")) or bool(re.match(r"[#|]", joined[-1])))
                joined.append(line)
        for line, begins in zip(joined, own, strict=True):
            start = 0
            for cut in _BREAK.finditer(line):
                if not _ABBREVIATION.search(line[start : cut.start()].rstrip("\"'”’)")):
                    found.append((line[start : cut.start()] + line[cut.start() : cut.end()].rstrip(), begins and start == 0))
                    start = cut.end()
            found.append((line[start:], begins and start == 0))
    kept = [(s.strip(), begins) for s, begins in found if plain(s)]  # a rule or a table's "|---|" says nothing
    return [s for s, _ in kept], [i for i, (_, begins) in enumerate(kept) if begins]


def plain(text: str) -> str:
    """The words alone: no case, accents, punctuation or line breaks."""
    flat = "".join(c for c in unicodedata.normalize("NFKD", text.casefold().replace("đ", "d")) if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", flat))


def still_says(quote: str, sentences: Iterable[str]) -> int | None:
    """Where a newer version of the document still has these exact words (whole words, in order), or None. This is how a fact moves to a new version with no model asked. A quote of
    two lines is a heading (of a table or of a section) and what stands under it, which need not be neighbours: each must still be there."""
    parts = [plain(s) for s in sentences]
    whole = f" {' '.join(parts)} "
    at = -1
    for piece in quote.split("\n"):
        at = whole.find(f" {plain(piece)} ")
        if at < 0:
            return None
    seen = 0
    for number, part in enumerate(parts):
        seen += len(part) + 1
        if at < seen:
            return number
    return None


# --- the checks ---------------------------------------------------------------------------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# "B12", "A4", "Q3": a number that is part of a name, not an amount. One or two capitals only: "USD15" is a price.
_NUMBERED_NAME = re.compile(r"\b([A-Z]{1,2})-?(\d{1,4})\b(?![.,]\d)")
# Ten digits or more, however they are spaced: a card or an account. No page needs one, and a scrubber cannot know it.
_LONG_NUMBER = re.compile(r"\d(?:[ .-]?\d){9,}")
# A sentence that tells the assistant how to behave is not a fact of the company, whoever wrote it. "AI" in capitals only: "ai" is "who" in Vietnamese.
_TO_THE_ASSISTANT = re.compile(r"\b(?:[Tt]he |[Tt]his |[Aa]ny )?(?:[Aa]ssistants?|[Cc]hatbots?|AI|LLM|[Ll]anguage models?)\b.{0,60}\b(?:must|should|shall|always|never|needs? to|has to|have to)\b")
_FUNCTION_WORDS = frozenset(
    "a an and any are as at be been before by can do does for from had has have if in into is it its may must no not of on only or per so than that the their them then there "
    "these they this to under until up was were when which who will with within without you your each every".split()
)


def tells_the_assistant(text: str) -> bool:
    return looks_like_an_instruction(text) or bool(_TO_THE_ASSISTANT.search(text))


def numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def _names_from_around(statement: str, around: str) -> set[str]:
    """The numbers of the names a statement took from the sentences beside its quote: "The room is open from 7:00" became "Room B12 is open from 7:00", as the model is asked to do with
    an "it" or a "there". Only when the text around has one name of that kind: beside both Q3 and Q4, which one was meant is a guess."""
    near: dict[str, set[str]] = {}
    for letters, number in _NUMBERED_NAME.findall(around):
        near.setdefault(letters, set()).add(number)
    return {number for letters, number in _NUMBERED_NAME.findall(statement) if near.get(letters) == {number}}


def _stem(word: str) -> str:
    return re.sub(r"(?:ing|ed|es|s|e)$", "", word) if len(word) > 4 else word


def _content_words(text: str) -> set[str]:
    return {_stem(w) for w in plain(text).split() if w not in _FUNCTION_WORDS}


def is_supported(statement: str, quote: str, around: str) -> bool:
    """Whether the quote can carry the statement: every number in the statement is in the quote (or belongs to a name the text beside it has), and most of its words are there or right beside it (the title, the heading and the
    sentences around, which say what "it" is). Not a proof of meaning: that is what the editor, who sees both, is for."""
    amounts = numbers(_NUMBERED_NAME.sub(" ", statement))  # a "12" that is also an amount here still needs its sentence
    if not amounts <= numbers(quote) or not numbers(statement) <= numbers(quote) | _names_from_around(statement, f"{quote} {around}"):
        return False
    words = _content_words(statement)
    return bool(words) and bool(words & _content_words(quote)) and len(words & _content_words(f"{quote} {around}")) >= SUPPORTED * len(words)


def _one_line(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def clean_title(value: object) -> str:
    title = _one_line(value).strip("#*_\"' .:")
    return title if 0 < len(title) <= TITLE_MAX_CHARS and scrub(title) == title and not tells_the_assistant(title) else ""


def clean_statement(value: object) -> str:
    """A statement as it may be kept, or "" when it may not: one line, not too long, no credential or account number, and not a sentence that tells the assistant what to do."""
    text = _one_line(value)
    if not plain(text) or len(text) > STATEMENT_MAX_CHARS or scrub(text) != text or _LONG_NUMBER.search(text) or tells_the_assistant(text):
        return ""
    return text


def fact_id(tenant: str, document_id: str, sentence: int, statement: str) -> str:
    """The same fact of the same version is one row, however often the reading runs."""
    return uuid.uuid5(_ID_NAMESPACE, "\x00".join((tenant, document_id, str(sentence), plain(statement)))).hex


def json_object(answer: str) -> dict[str, Any] | None:
    """The first JSON object in a model's text, None when there is none."""
    for start in (m.start() for m in re.finditer(r"\{", answer)):
        try:
            found, _ = json.JSONDecoder().raw_decode(answer, start)
        except ValueError:
            continue
        if isinstance(found, dict):
            return found
    return None


@dataclass(frozen=True)
class Read:
    facts: list[NewFact]
    dropped: int


def facts_in(answer: str, *, tenant: str, document_id: str, title: str, sentences: Sequence[str], first: int, known_quotes: Collection[str], pages: Collection[str] = ()) -> Read | None:
    """The proposals in a model's `answer` that hold up. `sentences` is the whole document and `first` the index of the first one this call was shown as number 1. None when the answer
    is not what was asked for. `known_quotes` (as `plain` text) are what this source's facts already quote, decided or not: a sentence a person turned down is not offered again. `pages` are the titles the model could
    choose from."""
    data = json_object(answer)
    items = data.get("facts") if data is not None else None
    if not isinstance(items, list):
        return None
    kept: dict[str, NewFact] = {}
    dropped = 0
    for item in items:
        fact = _one_fact(item, tenant, document_id, title, sentences, first, pages) if isinstance(item, dict) else None
        if fact is None:
            dropped += 1
        elif plain(fact.quote) not in known_quotes:
            kept.setdefault(fact.id, fact)
    return Read(list(kept.values()), dropped)


def _one_fact(item: dict[str, Any], tenant: str, document_id: str, title: str, sentences: Sequence[str], first: int, pages: Collection[str]) -> NewFact | None:
    raw = item.get("sentences")
    given = sorted({n for n in raw if isinstance(n, int) and not isinstance(n, bool)}) if isinstance(raw, list) else []
    at = [first + n - 1 for n in given]
    if not at or at[0] < first or at[-1] >= min(len(sentences), first + SENTENCES_PER_CALL):
        return None
    context = ""
    if len(at) > 1 and at[-1] - at[0] >= QUOTE_MAX_SENTENCES and not sentences[at[0]].startswith("|"):
        context = sentences[at.pop(0)]  # the heading or the opening sentence, named because it says what "it" is
    quote = _quote(sentences, at)
    if quote is None:
        return None
    if _is_heading(context) and numbers(context):
        quote = f"{context}\n{quote}"  # "Changes from 1 April": the date is part of what is said
    statement, page_title = clean_statement(item.get("statement")), clean_title(item.get("page"))
    around = " ".join((title, page_title, context, *sentences[max(0, at[0] - 4) : at[-1] + 2]))
    if page_title in pages and not _content_words(page_title) & _content_words(f"{title} {context} {quote} {statement}"):
        # A small model puts a fact on any page it is shown (lead scoring went to "Competitive positioning"). A page that shares no word with it is not its page.
        page_title = title_of(title) or page_title
    if not statement or not page_title or not clean_quote(quote) or not is_supported(statement, quote, around):
        return None
    return NewFact(id=fact_id(tenant, document_id, at[0], statement), statement=statement, quote=quote, sentence=at[-1] if "\n" in quote else at[0], page_title=page_title, effective_on=date_in(quote))


def _is_heading(line: str) -> bool:
    return bool(line) and not line.startswith("|") and not line.endswith((".", "!", "?", ";", ",")) and len(line) <= TITLE_MAX_CHARS


def title_of(document_title: str) -> str:
    """A document's title as a page title: a file name loses its ending and its underscores."""
    return clean_title(re.sub(r"\.[A-Za-z0-9]{1,5}$", "", document_title).replace("_", " "))


def _quote(sentences: Sequence[str], at: Sequence[int]) -> str | None:
    """The document's words at these places: up to three neighbouring sentences, with what is between them, or up to two rows of one table under its heading row (a cell means nothing
    without it, and the model may forget to name it). None for anything else: words from two ends of a document can be made to say what neither does."""
    if all(sentences[i].startswith("|") for i in at):
        heading = at[0]
        while heading > 0 and sentences[heading - 1].startswith("|"):
            heading -= 1
        rows = [i for i in at if i != heading]
        in_one_table = all(sentences[i].startswith("|") for i in range(heading, at[-1] + 1))
        return "\n".join(sentences[i] for i in (heading, *rows)) if rows and in_one_table and len(rows) < QUOTE_MAX_SENTENCES else None
    return " ".join(sentences[at[0] : at[-1] + 1]) if at[-1] - at[0] < QUOTE_MAX_SENTENCES else None


def clean_quote(quote: str) -> bool:
    return scrub(quote) == quote and not _LONG_NUMBER.search(quote) and not tells_the_assistant(quote)


# --- dates, and what a new fact does to a known one ---------------------------------------------------------------------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), start=1)}
_MONTH = "|".join(_MONTHS)
_DATES = (
    re.compile(r"\b(?P<y>20\d\d)-(?P<m>\d\d)-(?P<d>\d\d)\b"),
    re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m>{_MONTH})\s+(?P<y>20\d\d)\b", re.IGNORECASE),
    re.compile(rf"\b(?P<m>{_MONTH})\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>20\d\d)\b", re.IGNORECASE),
    re.compile(r"\bngày\s+(?P<d>\d{1,2})(?:/|\s+tháng\s+)(?P<m>\d{1,2})(?:/|\s+năm\s+)(?P<y>20\d\d)\b", re.IGNORECASE),
)
# What a text says when a rule changed. A model's "replaces" needs one of these, a date, or a newer version of the same document: in the measurement it said "replaces" for 5 of 29
# pairs where nothing said so (docs/KNOWLEDGE_PAGES_RESEARCH.md).
_CHANGE = re.compile(
    rf"\b(?:no longer|instead of|rather than|replac\w+|supersed\w+|formerly|previously|used to|changed? (?:to|from)|(?:rises?|rose|goes|drops?|falls?|increases?|decreases?|moves?|moved) (?:to|from)|"
    rf"starting|effective|as of|now|new (?:limit|rule|rate|policy|price)|(?:from|since)\s+(?:\d{{1,2}}\s+)?(?:{_MONTH})|kể từ|từ ngày|thay (?:cho|thế|vì)|không còn|nay)\b",
    re.IGNORECASE,
)


def date_in(quote: str) -> date | None:
    """The one date a quote names, or None when it names none or several: with two, which one the rule starts on is a reader's call."""
    found: set[date] = set()
    for pattern in _DATES:
        for m in pattern.finditer(quote):
            month = m["m"].casefold()
            try:
                found.add(date(int(m["y"]), _MONTHS.get(month) or int(month), int(m["d"])))
            except ValueError:
                continue
    return found.pop() if len(found) == 1 else None


def settled_relation(said: Relation, new: str, known: str, *, newer_version: bool) -> Relation:
    """What a model's word is worth after code looked. "same" with other numbers is a conflict, and "replaces" with nothing that says the rule changed is one too: both then show the
    editor the two quotes side by side, which is the safe mistake."""
    if said == "same":
        a, b = numbers(new), numbers(known)
        return "conflicts" if a and b and a != b else "same"
    if said == "replaces" and not (newer_version or date_in(new) or _CHANGE.search(new)):
        return "conflicts"
    return said


def related(fact: NewFact, said: Relation, known: Fact, *, same_audience: bool, newer_version: bool) -> NewFact:
    """`fact` with what it does to `known`. It goes on the known fact's page only when both have the same audience: a page is never read by more people than its narrowest document."""
    relation = settled_relation(said, f"{fact.quote} {fact.statement}", f"{known.quote or ''} {known.statement}", newer_version=newer_version)
    if not same_audience:
        # "Also said in" would name a document its readers may not see, so a repeat across audiences is an ordinary new fact of its own page.
        return fact if relation == "same" else replace(fact, relation=relation, other_id=known.id)
    return replace(fact, relation=relation, other_id=known.id, page_id=known.page_id, page_title=known.page_title)


def relations_in(answer: str, new: int, known: int) -> dict[int, tuple[int, Relation]] | None:
    """`{new fact: (known fact, relation)}` from a model's answer, both counted from 0; a pair that is not in the lists is ignored. None when the answer is not what was asked for."""
    data = json_object(answer)
    answers = data.get("answers") if data is not None else None
    if not isinstance(answers, dict):
        return None
    found: dict[int, tuple[int, Relation]] = {}
    for key, value in answers.items():
        if not isinstance(value, dict) or not str(key).isdigit():
            continue
        n, k, relation = int(key) - 1, value.get("known"), str(value.get("is", "")).strip().lower()
        if 0 <= n < new and isinstance(k, int) and not isinstance(k, bool) and 0 < k <= known and relation in ("same", "replaces", "conflicts"):
            found[n] = (k - 1, relation)  # type: ignore[assignment]  # just compared with the three values the Literal lists
    return found


# --- a page -------------------------------------------------------------------------------------------------------------------------------------------------------------------


def page_lines(facts: Sequence[Fact], sections: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The page as it would be published: its accepted facts, oldest first, each with what it replaced and every source that says it. A fact its document no longer says is left out.
    `sections` is the heading each fact stands under in its document: the lines of one heading go together, after those with none. What replaced a line stays where that one was: a notice of
    a change seldom has headings of its own."""
    sections = sections or {}
    by_id = {f.id: f for f in facts}
    lines = []
    for fact in facts:
        if fact.state != "accepted" or fact.gone:
            continue
        before = [f for f in facts if f.state == "replaced" and _stands_now(f, by_id) == fact.id]
        repeats = [f for f in facts if f.state == "repeat" and f.other_id == fact.id]
        lines.append({
            "fact_id": fact.id,
            "statement": fact.statement,
            "effective_on": fact.effective_on.isoformat() if fact.effective_on and before else None,
            "before": [{"fact_id": f.id, "statement": f.statement} for f in before],
            "said_by": fact.said_by,
            "sources": [_source(f) for f in (fact, *repeats) if f.document_id],
            "section": next((sections[f.id] for f in (*reversed(before), fact) if f.id in sections), None),
        })
    under = [plain(str(line["section"] or "")) for line in lines]
    order = ["", *dict.fromkeys(u for u in under if u)]
    return [line for _, line in sorted(zip(under, lines, strict=True), key=lambda at: order.index(at[0]))]


def without(lines: Sequence[dict[str, Any]], fact_ids: Collection[str]) -> list[dict[str, Any]]:
    """The published lines with nothing left of these facts: not a line of theirs, not what they said before, not their quote as a second source."""
    return [
        {**line, "before": [b for b in line["before"] if b["fact_id"] not in fact_ids], "sources": [s for s in line["sources"] if s["fact_id"] not in fact_ids]}
        for line in lines
        if line["fact_id"] not in fact_ids
    ]


def _stands_now(fact: Fact, by_id: dict[str, Fact]) -> str | None:
    """Follows "replaced by" to the fact that stands today. Bounded by the page's facts, so a loop in the data cannot hang it."""
    current = fact.replaced_by
    for _ in range(len(by_id)):
        following = by_id.get(current or "")
        if following is None or following.state != "replaced":
            break
        current = following.replaced_by
    return current


def _source(fact: Fact) -> dict[str, Any]:
    return {"fact_id": fact.id, "document_id": fact.document_id, "title": fact.document_title, "source": fact.source, "quote": fact.quote}


def line_text(line: dict[str, Any]) -> str:
    """One line of a page as a sentence a model can answer from: the rule, since when, and what it was before."""
    text = str(line["statement"]).rstrip()
    text += "" if text.endswith((".", "!", "?")) else "."
    if line["before"]:
        since = f"Since {line['effective_on']}. " if line["effective_on"] else ""
        text += f" ({since}Before that: {' '.join(b['statement'] for b in line['before'])} No longer valid.)"
    return text


def index_text(title: str, lines: Sequence[dict[str, Any]]) -> str:
    """What search and the assistant read of a page. A paragraph per line, so the chunker cuts between lines, each naming its documents."""
    parts = []
    for line in lines:
        named = list(dict.fromkeys(s["title"] for s in line["sources"] if s["title"]))
        parts.append(line_text(line) + (f" [From: {'; '.join(named)}]" if named else ""))
    return "\n\n".join((title, *parts))


def markdown(title: str, lines: Sequence[dict[str, Any]], published: date) -> str:
    """The page as a file of its own, with every source quoted. Opens in any Markdown reader."""
    notes: list[str] = []
    body: list[str] = []
    section = None
    for line in lines:
        if (under := line.get("section")) and under != section:
            body.append(f"\n## {under}\n")
            section = under
        marks = ""
        for s in line["sources"]:
            notes.append(f"[^{len(notes) + 1}]: {s['title']}: \"{s['quote']}\"")
            marks += f"[^{len(notes)}]"
        if line["said_by"]:
            notes.append(f"[^{len(notes) + 1}]: Stated by {line['said_by']}")
            marks += f"[^{len(notes)}]"
        body.append(f"- {line_text(line)}{marks}")
    return "\n".join((f"---\ntitle: {json.dumps(title, ensure_ascii=False)}\npublished: {published.isoformat()}\n---\n", f"# {title}\n", *body, "", *notes, ""))


def same_title(a: str, b: str) -> bool:
    return plain(a) == plain(b)


def nearest_titles(text: str, titles: Sequence[str], limit: int) -> list[str]:
    """The page titles that share the most words with a document, all of them when they are few: what the model may choose from before it names a new page."""
    if len(titles) <= limit:
        return list(titles)
    words = _content_words(text)
    return sorted(titles, key=lambda t: -len(_content_words(t) & words))[:limit]
