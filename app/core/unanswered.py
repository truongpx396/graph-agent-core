"""The questions an assistant could not answer: the pure half (docs/RETRIEVAL_AND_MODEL_PATTERNS.md 222). Whose are kept, who may read them, how a question's words are
cleaned, and which wordings are the same question. What makes a turn count as unanswered is `app/agent/runtime/unanswered.py`.

A question is a person's own words in a conversation that is theirs, and this list shows it to somebody else (constitution Principle II, "Unanswered questions"). So nothing
is kept unless the operator named the domain, only a knowledge editor reads the list, and it says neither who asked nor in which conversation.
"""
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from app.core.config import Settings
from app.core.knowledge_access import may_edit_knowledge
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx
from app.core.session_access import split_names
from app.ports.outbound.unanswered import Asked, Reason

QUESTION_MAX_CHARS = 300
# Wordings shown under a question beside its latest one. More would be a wall of text; the count says how many there were.
OTHER_WORDINGS = 4
# Two wordings are one question when they share this much of their words. High on purpose: a wrong merge hides a gap behind another one, a missed merge shows two lines.
SAME_QUESTION = 0.75


def kept_domains(s: Settings) -> frozenset[str]:
    """The domains whose unanswered questions are kept. Empty (the default) keeps none anywhere, and so does a deployment where nobody could read them."""
    if s.auth_mode != "headers" and not split_names(s.knowledge_editor_roles):
        return frozenset()
    return split_names(s.unanswered_question_domains)


def readable_domains(ctx: SecurityCtx, openable: Iterable[str], s: Settings) -> list[str]:
    """The domains whose questions this caller may read and settle: a knowledge editor's, of the named domains, the ones they may open themselves. Default-deny."""
    return sorted(kept_domains(s).intersection(openable)) if may_edit_knowledge(ctx, s) else []


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Seven digits or more, however they are spaced: a phone, a card, an account. An order or ticket number is shorter and says what the question is about.
_LONG_NUMBER = re.compile(r"\+?\d(?:[\s().-]{0,2}\d){6,}")


def cleaned(text: str) -> str:
    """What of a person's question is kept: one line, credentials, addresses and long numbers taken out, cut short. A name written in it stays: no pattern finds one."""
    text = _LONG_NUMBER.sub("[number]", _EMAIL.sub("[email]", scrub(text)))
    text = " ".join(text.split())
    return text if len(text) <= QUESTION_MAX_CHARS else text[: QUESTION_MAX_CHARS - 1].rstrip() + "…"


# Words that say a question is being asked and not what about. A language whose words are not here still merges, on more words.
_ASKING = frozenset(
    "a about am an and any are as at be been by can could d did do does for from get give had has have hello hey hi how i if in is it its ll m may me my need of on or our "
    "please re s shall should show t tell than thank thanks that the their there these they this those to us ve want was we were what whats when where which who why will with "
    "would you your".split()
)


def _word(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")) else word


def question_key(text: str) -> str:
    """The question's words, without accents, case, order or a plural "s". Empty when nothing says what it is about ("and why is that?")."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text.casefold().replace("đ", "d")) if not unicodedata.combining(c))
    return " ".join(sorted({_word(w) for w in re.findall(r"\w+", plain) if w not in _ASKING}))


@dataclass(frozen=True)
class OpenQuestion:
    domain: str
    question: str
    also_asked: list[str]  # other wordings, the most asked first
    searched_for: str | None
    reason: Reason
    times: int
    people: int
    last_asked: datetime
    keys: list[str]  # every wording it stands for: what settling it names


def _same(a: frozenset[str], b: frozenset[str]) -> bool:
    # Numbers must agree: "plan 2" and "plan 3" share most words and are two questions.
    if {w for w in a if w.isdigit()} != {w for w in b if w.isdigit()}:
        return False
    return len(a & b) >= SAME_QUESTION * len(a | b)


def merged(asked: Iterable[Asked]) -> list[OpenQuestion]:
    """One line per question, the most asked first, then the latest. Each wording joins the most asked one it matches, so a chain of near matches never links two that differ."""
    groups: list[tuple[frozenset[str], list[Asked]]] = []
    for wording in sorted(asked, key=lambda a: (-a.times, -a.last_asked.timestamp())):
        words = frozenset(wording.key.split())
        for lead, members in groups:
            if members[0].domain == wording.domain and _same(lead, words):
                members.append(wording)
                break
        else:
            groups.append((words, [wording]))
    questions = [
        OpenQuestion(
            domain=members[0].domain,
            question=members[0].question,
            also_asked=[m.question for m in members[1 : 1 + OTHER_WORDINGS]],
            searched_for=next((m.searched_for for m in members if m.searched_for), None),
            reason=members[0].reason,
            times=sum(m.times for m in members),
            people=len(frozenset().union(*(m.people for m in members))),
            last_asked=max(m.last_asked for m in members),
            keys=[m.key for m in members],
        )
        for _, members in groups
    ]
    return sorted(questions, key=lambda q: (-q.times, -q.last_asked.timestamp()))
