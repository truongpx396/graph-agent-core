"""Facts worth remembering from a conversation: the pure half (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 223). Where they are suggested, and which of a model's proposals reach the person.

A model reads the person's messages and proposes; nothing it says is taken on trust. Each proposal quotes the person, and one whose quote is not in what they wrote is dropped:
that is what keeps an invented fact, or one from a passage they only quoted, off the page. What is left is still only a question to them (constitution Principle VI).
"""
import json
import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from app.core.config import Settings
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx
from app.core.session_access import split_names
from app.ports.outbound.memory_suggestions import Suggestion

MOST_AT_ONCE = 3
FACT_MAX_CHARS = 200
SAID_MAX_CHARS = 300
SAID_MIN_CHARS = 4  # "yes" quotes nothing
# Two facts are one when they share this much of their words.
SAME_FACT = 0.6

# Fixed and arbitrary, like the ones in app/domains/ecorp/usecases.py and app/ingestion/ingestor.py: it must never change once chosen.
_ID_NAMESPACE = uuid.UUID("c1d7a4be-52f0-4e0b-9a63-7f1f6c2b9d38")
# Seven digits or more, however they are spaced: a phone, a card, an account. No memory needs one.
_LONG_NUMBER = re.compile(r"\d(?:[\s().-]{0,2}\d){6,}")
_NUMBER = re.compile(r"\d+")
# What the person quotes or pastes from someone else: a passage of three words or more between quotation marks, and a mail's quoted lines. An apostrophe opens nothing.
_QUOTED = re.compile(r"""["“„«](?=(?:[^"“”„«»]*\s){2})[^"“”„«»]+["”“»]|(?<!\w)['‘](?=(?:[^\n]*?\s){2}).+?['’](?!\w)|^\s*>.*$""", re.MULTILINE | re.DOTALL)


def suggested_in(domain: str, audience: str, s: Settings) -> bool:
    """Whether facts are suggested in this domain: only one the operator named (none by default), and never one built for customers, which has no memory by design."""
    return audience != "public" and domain in split_names(s.memory_suggestion_domains)


def _plain(text: str) -> str:
    """The words alone: no case, accents, punctuation or line breaks, so a quote still matches when the model tidied it."""
    flat = "".join(c for c in unicodedata.normalize("NFKD", text.casefold().replace("đ", "d")) if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", flat))


def suggestion_id(ctx: SecurityCtx, fact: str) -> str:
    """The same fact for the same person is one suggestion, and one memory, however often it comes up."""
    return uuid.uuid5(_ID_NAMESPACE, "\x00".join((ctx["tenant"], ctx["principal"], _plain(fact)))).hex


def _same(a: str, b: str) -> bool:
    one, other = set(_plain(a).split()), set(_plain(b).split())
    return bool(one and other) and set(_NUMBER.findall(a)) == set(_NUMBER.findall(b)) and len(one & other) >= SAME_FACT * len(one | other)


def is_known(fact: str, known: Iterable[str]) -> bool:
    return any(_same(fact, other) for other in known)


def _proposals(answer: str) -> list[Any] | None:
    """The first JSON list in the model's text, None when there is none."""
    for start in (m.start() for m in re.finditer(r"\[", answer)):
        try:
            found, _ = json.JSONDecoder().raw_decode(answer, start)
        except ValueError:
            continue
        if isinstance(found, list):
            return found
    return None


def _one_line(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def suggestions_in(answer: str, spoken: Sequence[str], ctx: SecurityCtx, known: Sequence[str] = ()) -> list[Suggestion] | None:
    """The proposals in a model's `answer` that hold up against `spoken`, the person's own messages. None when the answer is not the list it was asked for."""
    proposals = _proposals(answer)
    if proposals is None:
        return None
    # Cut at each quotation, so words from either side of one are not read as one phrase of theirs.
    heard = [_plain(part) for text in spoken for part in _QUOTED.sub("\0", text).split("\0")]
    kept: list[Suggestion] = []
    for item in proposals:
        fact, said = (_one_line(item.get("fact")), _one_line(item.get("said"))) if isinstance(item, dict) else ("", "")
        quote = _plain(said)
        if not _plain(fact) or len(fact) > FACT_MAX_CHARS or len(said) > SAID_MAX_CHARS or len(quote) < SAID_MIN_CHARS:
            continue
        if not any(quote in text for text in heard):
            continue  # not their words
        if not set(_NUMBER.findall(fact)) <= set(_NUMBER.findall(said)):
            continue  # a number they did not say there
        if any(scrub(text) != text or _LONG_NUMBER.search(text) for text in (fact, said)):
            continue  # a credential, a phone, an account: not something to keep
        if is_known(fact, [*known, *(s.fact for s in kept)]):
            continue
        kept.append(Suggestion(id=suggestion_id(ctx, fact), fact=fact, said=said))
    return kept[:MOST_AT_ONCE]
