"""What the output checks found reaches the turn's Langfuse trace as scores (RUNTIME_PATTERNS.md 127).

Real turns through the real graph; only the model and the trace are fakes. The fake trace keeps scores by id, as Langfuse does, so "sent twice" and "two
scores" are told apart.
"""
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph.build import GraphDeps
from app.agent.graph.citations import has_unsourced_marker
from app.agent.graph.messages import CONTEXT_GAP_KEY, RETRY_ARTIFACT_KEY
from app.agent.graph.output_checks import CHECKS
from app.agent.graph.retry import make_graph_node_no_answer
from app.agent.graph.stream_events import (
    STREAM_EVENT,
    announcing,
    note_verdict,
    nothing_to_show,
)
from app.agent.runtime import core as runtime_module
from app.agent.runtime import stream as stream_module
from app.agent.runtime.check_scores import CheckScores
from tests.agent.fakes import queue_llm
from tests.agent.runtime.test_streaming_terminal_events import (
    TEST_CTX,
    _FakeStreamGraph,
)
from tests.ecorp import ECORP_SYSTEM_PROMPT, build_graph

DEFERRAL = "I will use the search_docs tool to look up the refund policy for you."
GOOD = "Refunds are possible within thirty days of purchase, with a receipt."


class _Trace:
    id = "trace-1"

    def __init__(self):
        self.scores: dict[str, tuple[str, str]] = {}
        self.sent: list[dict] = []

    def update(self, **fields):
        pass

    def score(self, **fields):
        self.sent.append(fields)
        self.scores[fields["id"]] = (fields["name"], fields["value"])


async def _turn(monkeypatch, *replies, search=None):
    """One turn; returns what the client got and what the trace was scored with."""
    trace = _Trace()
    monkeypatch.setattr(stream_module, "_open_trace", lambda *a, **k: (trace, []))
    # The extra reply is for suggest_followups, which asks the model again after a cited answer.
    llm = queue_llm(*replies, AIMessage(content="[]"))
    graph = build_graph(GraphDeps(llm=llm, search_docs=search) if search else GraphDeps(llm=llm))

    async def fake_init_graph_async():
        return graph

    monkeypatch.setattr(runtime_module, "init_graph_async", fake_init_graph_async)
    events = [e async for e in stream_module.astream_events_turn("what is the refund policy?", str(uuid.uuid4()), TEST_CTX)]
    return events, trace


async def test_an_answer_no_check_fired_on_is_not_scored_at_all(monkeypatch):
    """No score is not "accurate": there is deliberately no passing value to filter by."""
    events, trace = await _turn(monkeypatch, AIMessage(content=GOOD))

    assert events[-1] == {"type": "done"}
    assert trace.sent == []


async def test_a_rejected_answer_that_a_retry_fixed_is_scored_as_fixed(monkeypatch):
    _, trace = await _turn(monkeypatch, AIMessage(content=DEFERRAL), AIMessage(content=GOOD))

    assert trace.scores == {
        "trace-1-answer_check-deferred": ("answer_check", "deferred"),
        "trace-1-answer_outcome": ("answer_outcome", "fixed_by_retry"),
    }
    assert {s["data_type"] for s in trace.sent} == {"CATEGORICAL"}


async def test_a_check_that_fires_on_every_retry_is_one_score_and_the_replacement_is_the_outcome(monkeypatch):
    _, trace = await _turn(monkeypatch, AIMessage(content=DEFERRAL), AIMessage(content=DEFERRAL))

    assert trace.scores == {
        "trace-1-answer_check-deferred": ("answer_check", "deferred"),
        "trace-1-answer_outcome": ("answer_outcome", "replaced_by_fallback"),
    }


async def test_an_answer_kept_although_a_check_still_fires_says_so(monkeypatch):
    """`too_short` is `trust_on_exhaust`: the person gets the short answer, and the trace must not read as if it were replaced."""
    events, trace = await _turn(monkeypatch, AIMessage(content="Yes."), AIMessage(content="Yes."))

    assert "".join(e["content"] for e in events if e["type"] == "token").endswith("Yes.")
    assert trace.scores["trace-1-answer_outcome"] == ("answer_outcome", "shown_with_finding")


async def test_a_turn_stopped_by_a_budget_is_scored_from_the_no_answer_node(monkeypatch):
    """`no_answer` is reached without `check_output` ever running as a node, so it has to report for itself."""
    spent = {"input_tokens": 10_000_000, "output_tokens": 0, "total_tokens": 10_000_000}

    _, trace = await _turn(monkeypatch, AIMessage(content="", usage_metadata=spent))

    assert trace.scores == {
        "trace-1-answer_check-too_short": ("answer_check", "too_short"),
        "trace-1-answer_outcome": ("answer_outcome", "replaced_by_fallback"),
    }


async def test_a_citation_number_nothing_offered_is_scored_although_the_answer_is_not_sent_back(monkeypatch):
    _, trace = await _turn(monkeypatch, AIMessage(content="Refunds are possible within thirty days of purchase [7]."))

    assert trace.scores == {"trace-1-answer_check-ungrounded_marker": ("answer_check", "ungrounded_marker")}


async def test_the_first_answer_restored_after_a_second_look_is_shown_with_its_finding(monkeypatch):
    """`context_gap` takes an answer back to look again; with nothing looked up the same answer is put back, which is not "fixed"."""

    async def search(query, ctx):
        return "[1] Ecorp was founded in 2021.", [{"marker": "[1]", "title": "History", "text": "Ecorp was founded in 2021.", "doc_id": "d1"}]

    gap = "The retrieved document does not provide that information."

    _, trace = await _turn(monkeypatch, AIMessage(content=gap), AIMessage(content="It is probably the sales team."), search=search)

    assert trace.scores == {
        "trace-1-answer_check-context_gap": ("answer_check", "context_gap"),
        "trace-1-answer_outcome": ("answer_outcome", "shown_with_finding"),
    }


async def test_a_budget_stop_on_a_second_look_does_not_call_the_restored_answer_fixed(monkeypatch):
    """`no_answer` judges through `check_output`, which restores the first answer and says so; `no_answer` must not overrule that with "passed"."""
    announced = []

    async def record(name, data, config=None):
        announced.append(data)

    monkeypatch.setattr("app.agent.graph.stream_events.adispatch_custom_event", record)
    first = AIMessage(content="The retrieved document does not provide that.", id="a1", additional_kwargs={RETRY_ARTIFACT_KEY: True, CONTEXT_GAP_KEY: True})
    state = {"messages": [HumanMessage(content="who works in engineering?"), first, AIMessage(content="Probably the sales team, I would say.", id="a2")], "citations": []}
    no_answer = make_graph_node_no_answer(system_prompt=ECORP_SYSTEM_PROMPT)

    await announcing(no_answer, nothing_to_show)(state, config={})

    assert announced == [{"type": "verdict", "fired": [], "answer": "kept"}]


async def test_a_nested_subagents_verdict_does_not_score_the_parents_answer():
    trace = _Trace()
    verdict = {"type": "verdict", "fired": ["deferred"], "answer": "replaced"}
    nested = {"event": "on_custom_event", "run_id": "r", "name": STREAM_EVENT, "metadata": {"subagent_name": "researcher"}, "data": verdict}
    fake_graph = _FakeStreamGraph([nested], [AIMessage(content=GOOD)])
    cfg = {"configurable": {"thread_id": "t", "ctx": TEST_CTX}}

    async for _ in stream_module._run_graph_stream(fake_graph, {}, cfg, stream_module._TurnTrace(trace)):
        pass

    assert trace.sent == []


@pytest.mark.parametrize(
    ("answers", "outcome"),
    [
        (["passed"], None),
        (["rejected", "passed"], "fixed_by_retry"),
        (["rejected", "replaced"], "replaced_by_fallback"),
        (["rejected", "kept"], "shown_with_finding"),
        (["rejected"], None),  # the turn ended mid-retry (a timeout, a stop): nothing reached the person, so no outcome
    ],
)
def test_the_outcome_follows_what_became_of_the_answer(answers, outcome):
    sent = []
    checks = CheckScores(lambda name, value, key: sent.append((name, value)))

    for answer in answers:
        checks.judged([], answer)

    assert sent == ([("answer_outcome", outcome)] if outcome else [])


def test_every_registered_check_scores_under_its_own_code():
    """Scores carry names from a closed set, never text from the turn."""
    sent = []
    CheckScores(lambda name, value, key: sent.append((value, key))).judged([check.code for check in CHECKS], "rejected")

    assert sent == [(check.code, check.code) for check in CHECKS]


def test_a_number_a_tool_gave_its_own_result_is_not_unsourced():
    """`search_docs` numbers its results outside `citations`, so counting only those would call a real source invented."""
    prefetched = [{"marker": "[1]"}]

    assert not has_unsourced_marker("Thirty days [1][2].", prefetched, ["[2] The refund window is thirty days."])
    assert has_unsourced_marker("Thirty days [1][9].", prefetched, ["[2] The refund window is thirty days."])
    assert not has_unsourced_marker("Thirty days.", [], [])


async def test_note_verdict_does_nothing_outside_announcing_and_adds_up_inside_it(monkeypatch):
    note_verdict(fired=["deferred"], answer="rejected")  # a direct call of a node, as a hundred unit tests do: no error, nothing kept

    announced = []

    async def record(name, data, config=None):
        announced.append(data)

    monkeypatch.setattr("app.agent.graph.stream_events.adispatch_custom_event", record)

    def node(state):
        note_verdict(fired=["too_short"], answer="rejected")
        note_verdict(answer="replaced")  # the later word on the answer wins
        return {}

    await announcing(node, lambda update: [])({}, config={})

    assert announced == [{"type": "verdict", "fired": ["too_short"], "answer": "replaced"}]
