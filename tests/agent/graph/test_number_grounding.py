"""A figure in an answer must be one a tool returned (pattern 180): the detector, the check's place in the registry, and a whole finance turn where an invented figure is
sent back and the corrected answer is the one shown.

The detector is deliberately crude (it compares values, not meaning), so what these tests pin is the two things it must get right: the invented, summed, rounded and derived
figure is caught, and an honest answer (a figure quoted in a different format, an identifier, a date, a list marker, a number the person typed) is never sent back."""
from decimal import Decimal

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph.build import GraphDeps
from app.agent.graph.number_grounding import (
    known_values,
    stated_figures,
    ungrounded_figures,
)
from app.agent.graph.output_checks import CHECKS, check_for, fallback_message
from app.agent.graph.routing import graph_node_check_output
from app.core import metrics
from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN, FINANCE_MANIFEST
from app.domains.finance.ports import ledger_store
from tests.conftest import TEST_CTX, metric_value
from tests.ecorp import ECORP_SYSTEM_PROMPT, build_graph
from tests.fakes.ledger import InMemoryLedgerStore

RESULT = (
    "Reconciliation 2026-11-01 to 2026-11-30.\nBank lines in the period: 102: 90 matched, 3 partial, 3 duplicate, 6 unmatched.\n"
    "Amount in unmatched and duplicate lines, by currency: 6,110.00 EUR; 7,640.15 USD.\n- INV-0102 (ERP-102): 2,000.00 USD, settled"
)


@pytest.mark.parametrize(
    "answer",
    [
        "Of the 102 bank lines, 90 matched and 6 were unmatched.",
        "6110 EUR is in unmatched and duplicate lines, and 7,640.15 USD too.",  # a different format of the same figure
        "That is 6,110.00 EUR, in two lines.",
        "Invoice INV-0102 is settled for 2000 USD.",
        "Invoice 102 is settled.",  # the number inside an identifier, said bare
        "For 2026-11-01 to 2026-11-30, 102 lines.",  # a date is not a figure
        "1. Unmatched lines\n2) Duplicates\n- 3. a nested list marker, then 102 lines",  # list markers
        "90 matched [1] and 6 did not [2].",  # citation markers
        "No figures here at all.",
    ],
)
def test_an_answer_that_only_quotes_the_results_is_never_sent_back(answer):
    assert ungrounded_figures(answer, [RESULT]) == []


@pytest.mark.parametrize(
    ("answer", "invented"),
    [
        ("90 of 102 is about 88%, so most lines matched.", ["88"]),  # a percentage the model worked out
        ("That is 6,000.00 USD in all.", ["6,000.00"]),  # a sum of two figures it was given
        ("Of the 102 lines, 86 matched.", ["86"]),  # one wrong count among right ones
        ("About 3,200 EUR was paid twice.", ["3,200"]),  # rounded
        ("The 6 unmatched lines total 21,000.00 USD.", ["21,000.00"]),
        ("I count 4 unmatched lines.", ["4"]),  # a miscount of the one thing the result states exactly
    ],
)
def test_an_invented_summed_rounded_or_derived_figure_is_caught(answer, invented):
    found = ungrounded_figures(answer, [RESULT])
    assert found
    assert invented[0] in found


def test_a_value_present_anywhere_in_the_results_is_grounded_even_if_it_means_something_else():
    # Crude on purpose (module docstring): "3" is in the result as a count of partial lines, so a wrong "3 duplicates" is not caught by value.
    assert ungrounded_figures("There were 3 duplicates.", [RESULT]) == []


def test_a_number_the_person_typed_may_be_quoted_back():
    assert ungrounded_figures("You said 1,500 USD; I have no such line.", [RESULT]) == ["1,500"]
    assert ungrounded_figures("You said 1,500 USD; I have no such line.", [RESULT, "is there a 1,500 USD payment?"]) == []


def test_no_tool_result_at_all_means_every_figure_is_invented():
    assert ungrounded_figures("There were 94 lines.", []) == ["94"]


def test_known_values_compare_numbers_not_spellings():
    assert known_values(["3,210.00 and 3210 and 0042"]) == {Decimal("3210"), Decimal("42")}
    assert stated_figures("85 and 85 and 85.0") == ["85", "85.0"]


def _state(answer, tool_result=RESULT, question="How does 2026-11-01 to 2026-11-30 stand?"):
    return {
        "messages": [
            HumanMessage(content=question),
            AIMessage(content="", tool_calls=[{"name": "reconciliation_summary", "args": {}, "id": "c1", "type": "tool_call"}]),
            ToolMessage(content=tool_result, tool_call_id="c1", name="reconciliation_summary"),
            AIMessage(content=answer),
        ],
        "citations": [],
    }


def _judge(state, numbers_from_tools):
    return graph_node_check_output(state, ECORP_SYSTEM_PROMPT, numbers_from_tools=numbers_from_tools)


def test_the_check_is_registered_below_claimed_unrun_and_above_deferred_and_never_trusted():
    codes = [c.code for c in CHECKS]
    assert codes.index("claimed_unrun") < codes.index("ungrounded_number") < codes.index("deferred")
    assert not check_for("ungrounded_number").trust_on_exhaust
    assert "can't give you figures" in fallback_message("ungrounded_number")


def test_only_a_domain_that_asks_for_it_is_checked():
    answer = "About 88% of the 102 lines matched, which is good for a month end."
    assert "ungrounded_number" in _judge(_state(answer), numbers_from_tools=True)["output_findings"]
    assert "ungrounded_number" not in _judge(_state(answer), numbers_from_tools=False)["output_findings"]
    assert FINANCE_MANIFEST.numbers_from_tools is True


def test_an_honest_answer_passes_and_the_finding_is_counted_when_it_does_not():
    before = metric_value(metrics.agent_ungrounded_number_total)

    assert _judge(_state("Of the 102 lines in the period, 90 matched and 6 were unmatched."), True)["output_findings"] == {}
    assert metric_value(metrics.agent_ungrounded_number_total) == before
    _judge(_state("Of the 102 lines in the period, 86 matched and 6 were unmatched."), True)
    assert metric_value(metrics.agent_ungrounded_number_total) == before + 1


def test_a_figure_the_person_typed_is_quotable_in_the_judged_turn_but_not_from_an_earlier_one():
    answer = "No payment of 1,500 USD appears among the 102 lines of the period, so nothing matches it."
    asked = _state(answer, question="Is there a payment of 1,500 USD in 2026-11-01 to 2026-11-30?")
    assert _judge(asked, True)["output_findings"] == {}

    earlier = _state(answer)  # the same figure, but the person never said it this turn
    earlier["messages"] = [HumanMessage(content="Is there a payment of 1,500 USD?"), AIMessage(content="No."), *earlier["messages"]]
    assert "ungrounded_number" in _judge(earlier, True)["output_findings"]


def test_the_retry_text_names_the_figures_and_says_what_to_do():
    findings = _judge(_state("About 88% of the 102 lines matched, which is good for a month end."), True)["output_findings"]

    feedback = check_for("ungrounded_number").feedback
    assert feedback is not None
    text = feedback(findings["ungrounded_number"])
    assert "88" in text
    assert "no tool returned" in text
    assert "do not add, subtract, round" in text


def _config():
    return {"configurable": {"thread_id": "finance-thread", "ctx": TEST_CTX}}


def _scripted(*messages):
    return GenericFakeChatModel(messages=iter(messages))


def _call_summary():
    return AIMessage(content="", tool_calls=[{"name": "reconciliation_summary", "args": {"start": "2026-11-01", "end": "2026-11-30"}, "id": "c1"}])


ASK = "How does the bank reconciliation for 2026-11-01 to 2026-11-30 stand?"
INVENTED = "About 88% of the lines matched this month, so the close is in good shape and only a few lines need anybody's attention."
HONEST = "Of the 102 bank lines in the period, 90 matched and 6 were unmatched, so those 6 need a person to place them."


async def test_a_whole_turn_an_invented_figure_is_sent_back_and_the_corrected_answer_is_shown():
    before = metric_value(metrics.agent_ungrounded_number_total)
    with ledger_store.overriding(InMemoryLedgerStore.seeded("ecorp")):
        graph = build_graph(GraphDeps(llm=_scripted(_call_summary(), AIMessage(content=INVENTED), AIMessage(content=HONEST))), manifest=FINANCE_MANIFEST, domain=FINANCE_DOMAIN_PLUGIN)

        result = await graph.ainvoke({"messages": [HumanMessage(content=ASK)]}, config=_config())

    assert result["messages"][-1].content == HONEST
    assert metric_value(metrics.agent_ungrounded_number_total) == before + 1  # the invented answer was judged once and sent back, not shown


async def test_a_whole_turn_an_answer_that_keeps_inventing_is_replaced_not_shown():
    with ledger_store.overriding(InMemoryLedgerStore.seeded("ecorp")):
        graph = build_graph(GraphDeps(llm=_scripted(_call_summary(), *[AIMessage(content=INVENTED)] * 10)), manifest=FINANCE_MANIFEST, domain=FINANCE_DOMAIN_PLUGIN)

        result = await graph.ainvoke({"messages": [HumanMessage(content=ASK)]}, config=_config())

    assert result["messages"][-1].content == fallback_message("ungrounded_number")
    assert "88%" not in result["messages"][-1].content
