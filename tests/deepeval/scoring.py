"""What a case says about a turn, and the report of it.

Two kinds of check, neither of which fails the run (constitution: LLM-judged signals are advisory, and one run of a model is one sample):
- `expect`: a fact about what happened (a tool ran, an approval was asked, nothing was written). No judge.
- `judged` / `faithful`: a judge's verdict on the words.
A failed check is not silent, which is what the old `flaky=True` warnings were: every check is in the table at the end of the run, in the CI run
summary, and any failure raises a warning annotation. The run itself fails only when a case could not be run (`harness.HarnessError`, an
unreachable gateway, no judge able to answer).
"""
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tests.deepeval.harness import Turn


@dataclass(frozen=True)
class Check:
    case: str
    name: str
    passed: bool
    detail: str
    graded_by: str  # the judge model, or "" for a fact


RESULTS: dict[tuple[str, str], Check] = {}  # by case and name, so a rerun of a case replaces its own rows
MODEL_CALLS: dict[str, int] = {}  # calls to the model under test, by case
# A claim the retrieved text contradicts is a finding; the slack absorbs one unsure verdict in a long answer.
_FAITHFUL_AT = 0.8


class Scorer:
    def __init__(self, case: str, judge: Any) -> None:
        self.case, self._judge = case, judge

    def expect(self, name: str, ok: bool, detail: str = "") -> None:
        RESULTS[(self.case, name)] = Check(self.case, name, bool(ok), "" if ok else detail, "")

    async def judged(self, name: str, turn: Turn, *rules: str) -> None:
        """Pass or fail on `rules`, applied to the question, the answer and the evidence (what was retrieved, called and approved)."""
        from deepeval.metrics import GEval
        from deepeval.test_case import LLMTestCase, SingleTurnParams

        metric = GEval(
            name=name,
            model=self._judge,
            evaluation_steps=["The Context is everything the assistant was given and did in this turn.", *rules],
            evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.CONTEXT],
            strict_mode=True,
        )
        case = LLMTestCase(input=turn.question, actual_output=turn.answer or "(no answer)", context=[turn.evidence()])
        await self._measure(name, metric, case, lambda score: score >= 1)

    async def faithful(self, name: str, turn: Turn) -> None:
        """Does anything in the answer CONTRADICT what this turn retrieved? It cannot see an invented fact the text never mentions:
        deepeval counts such a claim as faithful. Use `judged` for that."""
        from deepeval.metrics import FaithfulnessMetric
        from deepeval.test_case import LLMTestCase

        if not turn.retrieved:
            self.expect(name, False, "nothing was retrieved, so there is nothing to be faithful to")
            return
        metric = FaithfulnessMetric(model=self._judge, threshold=_FAITHFUL_AT)
        case = LLMTestCase(input=turn.question, actual_output=turn.answer or "(no answer)", retrieval_context=turn.retrieved)
        await self._measure(name, metric, case, lambda score: score >= _FAITHFUL_AT)

    async def _measure(self, name: str, metric: Any, case: Any, passes: Callable[[float], bool]) -> None:
        await metric.a_measure(case, _show_indicator=False)
        passed = passes(metric.score)
        detail = "" if passed else f"{metric.reason} | answer: {case.actual_output}"
        RESULTS[(self.case, name)] = Check(self.case, name, passed, detail, self._judge.last_used)


def _cell(text: str, limit: int = 400) -> str:
    return " ".join(text.split()).replace("|", "/")[:limit]


def report() -> str:
    """Markdown: the failures in full first, then one line per check."""
    checks = list(RESULTS.values())
    failed = [c for c in checks if not c.passed]
    lines = [f"### DeepEval: {len(checks) - len(failed)} of {len(checks)} checks passed, {sum(MODEL_CALLS.values())} calls to the model under test"]
    if failed:
        lines += ["", "| failed check | case | graded by | why |", "|---|---|---|---|"]
        lines += [f"| {_cell(c.name)} | {c.case} | {c.graded_by or 'fact'} | {_cell(c.detail)} |" for c in failed]
    lines += ["", "<details><summary>every check</summary>", "", "| result | case | check |", "|---|---|---|"]
    lines += [f"| {'pass' if c.passed else 'FAIL'} | {c.case} | {_cell(c.name)} |" for c in checks]
    return "\n".join([*lines, "", "</details>"])


def publish(write_line: Callable[[str], None]) -> None:
    """Prints the report, and in CI puts it in the run summary with a warning when anything failed."""
    if not RESULTS:
        return
    text = report()
    write_line(text)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    failed = sum(not c.passed for c in RESULTS.values())
    if failed and os.environ.get("GITHUB_ACTIONS"):
        write_line(f"::warning title=DeepEval::{failed} of {len(RESULTS)} checks failed: see the run summary")
