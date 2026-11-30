"""What the output checks found, as scores on the turn's Langfuse trace (RUNTIME_PATTERNS.md 127).

Two categorical scores, both from closed sets (names of checks and of outcomes, never text from the turn):
- `answer_check`: one per check that fired, whatever happened next. The codes are `graph/output_checks.py`'s, plus the two things `check_output` puts right
  itself: `misattributed` (a marker its source does not support) and `ungrounded_marker` (a number nothing offered);
- `answer_outcome`: what became of an answer that was sent back: `fixed_by_retry`, `shown_with_finding` or `replaced_by_fallback`.

A turn where nothing fired gets neither. That is not "accurate": these are pattern-matching rules, so a missing score says only that none of them matched,
and a score that is there says a rule matched, not that the answer was wrong.
"""
from collections.abc import Callable, Iterable

# `(name, value, key)`: scores with one name and key on one trace replace each other.
Score = Callable[[str, str, str], None]

_OUTCOMES = {"kept": "shown_with_finding", "replaced": "replaced_by_fallback"}


class CheckScores:
    """One run's verdicts, in the order the judging nodes announce them. Each is sent as it arrives, so a turn that later times out or is stopped keeps what
    was already found."""

    def __init__(self, score: Score) -> None:
        self._score = score
        self._sent_back = False

    def judged(self, fired: Iterable[str], answer: str | None) -> None:
        for code in fired:
            self._score("answer_check", code, code)  # keyed by the code: the same check on a retry is one score, not two
        if answer == "rejected":
            self._sent_back = True
            return
        outcome = _OUTCOMES.get(answer or "")
        if outcome is None and answer == "passed" and self._sent_back:
            outcome = "fixed_by_retry"
        if outcome is not None:
            self._score("answer_outcome", outcome, "")
