"""A figure in an answer must be one a tool returned (pattern 180).

For a domain whose numbers are money (`AgentManifest.numbers_from_tools`), the model never produces a figure: a tool computes it from the ledger and the model quotes it. This is the
check that holds the model to that. Every number the answer states is compared with every number in this turn's tool results and in the person's own message; one that is in neither
is sent back, whether the model invented it, added two amounts, worked out a percentage or rounded.

Deliberately strict on the answer and liberal on the sources. The answer's numbers are the ones it states as figures: not a list marker (`1.`), not a citation marker (`[1]`), not the
digits inside a name or an identifier (`INV-0042`, `L0082`) and not a date (`2026-11-30`: a hyphen on either side). The sources are every run of digits anywhere in the tool results,
so `INV-0042` and `42` agree and `3,210.00` and `3210` are the same figure. Crude on purpose, like its neighbours: it compares values, not meaning, so a wrong figure that happens to
equal another one in the results passes; what it removes is the invented, summed and rounded figure, which is the failure that costs a controller their trust.
"""
import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

# What an answer states as a figure: 17,500,000 / 3,210.00 / 85 / 0.5, with nothing word-like or hyphenated against either side.
_STATED = re.compile(r"(?<![\w.,\-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w\-]|\.\d)")
# A source's digits, anywhere: the same number inside a longer identifier counts.
_ANY = re.compile(r"\d[\d,]*(?:\.\d+)?")
_LIST_MARKER = re.compile(r"(?m)^[ \t]*(?:[-*][ \t]+)?\d+[.)][ \t]+")
_CITATION = re.compile(r"\[\d+\]")


def _value(token: str) -> Decimal | None:
    try:
        return Decimal(token.replace(",", "").strip("."))
    except InvalidOperation:
        return None


def known_values(texts: Iterable[str]) -> set[Decimal]:
    """Every number written anywhere in `texts`, as a value (`3,210.00` and `3210` are one)."""
    found: set[Decimal] = set()
    for text in texts:
        for token in _ANY.findall(text):
            number = _value(token.rstrip(","))
            if number is not None:
                found.add(number)
    return found


def stated_figures(answer: str) -> list[str]:
    """The figures an answer states, as written, in order and once each."""
    text = _CITATION.sub("", _LIST_MARKER.sub("", answer))
    seen: list[str] = []
    for match in _STATED.finditer(text):
        if match.group(1) not in seen:
            seen.append(match.group(1))
    return seen


def ungrounded_figures(answer: str, sources: Iterable[str]) -> list[str]:
    """The figures in `answer` that no text in `sources` contains: `[]` for an answer whose every figure was returned (or said by the person)."""
    known = known_values(sources)
    return [token for token in stated_figures(answer) if (number := _value(token)) is not None and number not in known]
