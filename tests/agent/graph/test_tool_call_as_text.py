"""An answer that prints a call to one of the domain's tools ran nothing, so it is sent back (GRAPH_PATTERNS.md pattern 109)."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph.output_guardrails import writes_tool_call_as_text
from app.agent.graph.routing import graph_node_check_output

TOOLS = frozenset({"log_lead_interaction", "list_recent_incidents", "calculator"})
# Shapes qwen2.5:7b actually produced.
PRINTED_CALLS = [
    'log_lead_interaction({"contact": "jordan@example.com", "name": "Jordan"})',
    'ronics list_recent_incidents("Dashboard loading issue", "normal", null)',  # positional arguments, behind a stray fragment
    "calculator(expression='2+2')",
    'Let me check.\n\n```json\n{\n    "name": "list_recent_incidents",\n    "arguments": {}\n}\n```',
]


@pytest.mark.parametrize("answer", PRINTED_CALLS)
def test_a_printed_call_is_rejected(answer):
    result = graph_node_check_output(
        {"messages": [HumanMessage(content="do it"), AIMessage(content=answer)], "citations": []}, system_prompt="", tool_names=TOOLS
    )

    assert result["last_retry_reason"] == "call_as_text"
    assert result["output_findings"]["call_as_text"] in TOOLS  # the feedback names it


@pytest.mark.parametrize(
    "answer",
    [
        "I used list_recent_incidents to look: nothing matches.",
        "The calculator (a plain arithmetic tool) cannot hold a loop.",
        'A package.json needs a "name": "calculator" entry and a version.',
        'send_email({"to": "a@example.com"}) is not one of this domain\'s tools.',
    ],
)
def test_naming_a_tool_is_not_calling_it(answer):
    assert not writes_tool_call_as_text(answer, TOOLS)


# ---- a call the turn really made, quoted back, is a report (Langfuse trace 399de3f8) -------------------------------------------------
SEARCH = frozenset({"skill_search", "calculator", "log_lead_interaction"})


def _turn_with_call(name: str, args: dict):
    """A turn in which `name` really ran with `args`, as the graph keeps it."""
    return [
        HumanMessage(content="a system run opens"),
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call-1"}]),
        ToolMessage(content="found it", tool_call_id="call-1", name=name),
    ]


def test_quoting_back_a_call_that_really_ran_is_a_report_not_a_fabrication():
    messages = _turn_with_call("skill_search", {"query": "mail-customer-complaint"})
    answer = 'I looked the playbook up with skill_search("mail-customer-complaint") and followed it.'

    assert writes_tool_call_as_text(answer, SEARCH, messages) is None
    assert writes_tool_call_as_text(answer, SEARCH) == "skill_search"  # no turn to check it against: as before


@pytest.mark.parametrize(
    "answer",
    [
        'skill_search({"query": "mail-customer-complaint"})',
        "skill_search(query='mail-customer-complaint')",
        'Let me check.\n```json\n{"name": "skill_search", "arguments": {"query": "mail-customer-complaint"}}\n```',
    ],
)
def test_every_shape_of_a_quoted_real_call_is_a_report(answer):
    messages = _turn_with_call("skill_search", {"query": "mail-customer-complaint"})

    assert writes_tool_call_as_text(answer, SEARCH, messages) is None


@pytest.mark.parametrize(
    "answer",
    [
        'skill_search("refund-policy")',  # the tool ran, but not with this
        'skill_search({"query": "mail-customer-complaint", "limit": 50})',  # the real call's argument plus one it never had
        "skill_search(query='mail-customer-complaint', limit=50)",
        'log_lead_interaction({"contact": "jordan@example.com"})',  # a different tool that never ran
    ],
)
def test_a_written_call_with_anything_the_real_call_did_not_carry_is_still_sent_back(answer):
    messages = _turn_with_call("skill_search", {"query": "mail-customer-complaint"})

    assert writes_tool_call_as_text(answer, SEARCH, messages)


def test_a_call_that_ran_in_an_earlier_turn_does_not_excuse_this_turns_text():
    earlier = _turn_with_call("skill_search", {"query": "mail-customer-complaint"})
    messages = [*earlier, AIMessage(content="done"), HumanMessage(content="again, please")]

    assert writes_tool_call_as_text('skill_search("mail-customer-complaint")', SEARCH, messages) == "skill_search"


def test_brackets_and_quotes_inside_a_value_do_not_cut_a_written_call_short():
    args = {"expression": "(2+3)*4 and 'x'"}
    messages = _turn_with_call("calculator", args)

    assert writes_tool_call_as_text('calculator(expression="(2+3)*4 and \'x\'")', SEARCH, messages) is None
    assert writes_tool_call_as_text('calculator(expression="(2+3)*4", other="(9)")', SEARCH, messages) == "calculator"


def test_check_output_lets_a_report_of_a_real_call_through_and_still_fires_on_a_fabricated_one():
    report = 'The playbook came from skill_search("mail-customer-complaint"), which I ran first, and I followed it step by step.'
    fabricated = 'Let me look: skill_search("refund-policy") will tell us what applies to this customer message.'

    for answer, fires in ((report, False), (fabricated, True)):
        state = {"messages": [*_turn_with_call("skill_search", {"query": "mail-customer-complaint"}), AIMessage(content=answer)], "citations": []}
        result = graph_node_check_output(state, system_prompt="", tool_names=SEARCH)
        assert (result.get("last_retry_reason") == "call_as_text") is fires
