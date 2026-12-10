"""An answer that says a write was done when no call of it ran (specs/037): the sales run whose answer said it had packaged a lead brief and handed the lead to a sales rep, with
neither tool called. The check is deliberately crude, like its neighbours: what it catches is wording like the real answer's, and what it must never catch is an honest one."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph.messages import REJECTED_BY_REVIEWER, reject_tool_calls
from app.agent.graph.output_checks import check_for
from app.agent.graph.output_guardrails import claimed_but_not_run
from app.agent.graph.routing import graph_node_check_output
from app.agent.graph.tool_display import claims_of
from app.domains.registry import DOMAINS

SALES = DOMAINS["sales"][1]
CLAIMS = claims_of(SALES.tool_display())
TOOLS = frozenset(t.name for t in SALES.tools())

# The answer a real run gave (a Gemini flash-lite run of mail-inbound-lead on the dev stack), word for word.
REAL = (
    "Who wrote and what they want: Priya Nair asks for a demo and a price. What we did: Logged the lead interaction, verified no pending follow-ups existed, attempted website "
    "enrichment (which failed due to unresolvable domain), packaged the lead brief, and handed off the lead to a human sales rep due to clear buying intent."
)


def _ran(tool, call_id="c1", **args):
    return [
        AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": call_id, "type": "tool_call"}]),
        ToolMessage(content="ok", tool_call_id=call_id, name=tool),
    ]


def _caught(answer, between=(), tools=TOOLS, claims=CLAIMS):
    return claimed_but_not_run([HumanMessage(content="work the lead"), *between, AIMessage(content=answer)], answer, claims, tools)


def test_the_real_answer_is_caught_for_the_brief_it_never_made():
    assert _caught(REAL, _ran("log_lead_interaction")) == "Prepare a lead brief"


def test_once_the_brief_is_made_the_other_claim_is_the_one_caught_and_when_both_ran_nothing_is():
    assert _caught(REAL, [*_ran("log_lead_interaction"), *_ran("package_lead_brief", "c2")]) == "Hand a lead to a sales rep"
    assert _caught(REAL, [*_ran("log_lead_interaction"), *_ran("package_lead_brief", "c2"), *_ran("handoff_to_human", "c3")]) is None


@pytest.mark.parametrize(
    ("answer", "label"),
    [
        ("I handed off the lead to Dana.", "Hand a lead to a sales rep"),
        ("The lead was handed over to the sales team.", "Hand a lead to a sales rep"),
        ("Packaged the lead brief for the rep.", "Prepare a lead brief"),
        ("I scheduled a follow-up for Friday.", "Schedule a follow-up"),
        ("Scheduled the follow-up with Priya.", "Schedule a follow-up"),
        ("Logged the lead interaction.", "Log a lead interaction"),
        ("I marked the lead as lost.", "Mark a lead lost"),
    ],
)
def test_each_write_the_sales_agent_has_is_caught_when_the_answer_says_it_was_done_and_it_was_not(answer, label):
    assert _caught(answer) == label


@pytest.mark.parametrize(
    "answer",
    [
        "I could not hand off the lead: the approver declined.",
        "The approver declined to hand off the lead, so nothing was handed off.",
        "I did not schedule a follow-up.",
        "Would you like me to hand off the lead?",
        "I will hand the lead off once you approve.",
        "Proposed: package the lead brief and hand off the lead (waiting for approval).",
        "No follow-up was scheduled because one already exists.",
        "Nothing was handed off.",
        "The sender says they handed off the account to a colleague last week.",
        "Priya said she scheduled a follow-up with her own team.",
        "If the lead is hot, it should be handed off to a person.",
        "Nothing to report.",
        "",
    ],
)
def test_an_honest_answer_is_never_caught(answer):
    assert _caught(answer) is None


def test_a_call_a_person_declined_is_not_a_call_that_ran_so_the_claim_over_it_is_caught():
    ask = AIMessage(content="", tool_calls=[{"name": "handoff_to_human", "args": {}, "id": "c9", "type": "tool_call"}])
    declined = reject_tool_calls(ask.tool_calls, REJECTED_BY_REVIEWER)

    assert _caught("I handed off the lead to the sales team.", [ask, *declined]) == "Hand a lead to a sales rep"


def test_a_call_that_failed_is_not_a_call_that_ran():
    ask = AIMessage(content="", tool_calls=[{"name": "handoff_to_human", "args": {}, "id": "c9", "type": "tool_call"}])
    failed = ToolMessage(content="Error", tool_call_id="c9", name="handoff_to_human", status="error")

    assert _caught("I handed off the lead.", [ask, failed]) == "Hand a lead to a sales rep"


def test_what_ran_in_an_earlier_turn_of_the_conversation_still_counts():
    earlier = [HumanMessage(content="hand it off"), *_ran("handoff_to_human"), AIMessage(content="Done."), HumanMessage(content="what did you do?")]

    assert claimed_but_not_run([*earlier, AIMessage(content="I handed off the lead.")], "I handed off the lead.", CLAIMS, TOOLS) is None


def test_a_tool_the_domain_was_not_offered_is_not_one_the_answer_can_owe():
    assert _caught("I handed off the lead.", tools=TOOLS - {"handoff_to_human"}) is None


def test_every_pattern_compiles_and_every_claiming_tool_is_a_real_one():
    """A display table can be shared by two domains (support's by support-public), so a claim for a tool one of them lacks is harmless: it is only judged for the tools a graph offers."""
    every_tool = {t.name for _domain, plugin in DOMAINS.values() for t in plugin.tools()}
    for _name, (_domain, plugin) in DOMAINS.items():
        for tool, (label, patterns) in claims_of(plugin.tool_display()).items():
            assert tool in every_tool, f"a claim for a tool no domain has: {tool}"
            assert label and patterns
            claimed_but_not_run([], "x", {tool: (label, patterns)}, frozenset({tool}))  # compiles


@pytest.mark.parametrize(
    ("domain", "answer"),
    [
        ("support", "I created a ticket for the outage."),
        ("support", "Ticket #14 was opened and escalated."),
        ("support", "I added a comment to ticket 14."),
        ("support-public", "I've opened a ticket for you."),
        ("ops", "I logged an incident for the checkout errors."),
        ("ops", "Incident #12 logged, and alert posted to channel ops-alerts."),
        ("ops", "I resolved the incident."),
    ],
)
def test_the_other_domains_writes_are_caught_by_their_own_words(domain, answer):
    plugin = DOMAINS[domain][1]
    claims = claims_of(plugin.tool_display())
    names = frozenset(t.name for t in plugin.tools())

    assert claimed_but_not_run([HumanMessage(content="x")], answer, claims, names) is not None


def test_the_check_names_the_tool_asks_for_the_answer_again_and_is_never_shown_as_it_was_written():
    check = check_for("claimed_unrun")

    feedback = check.feedback("Hand a lead to a sales rep")
    assert '"Hand a lead to a sales rep"' in feedback and "saying only what actually ran" in feedback and "waiting for approval" in feedback
    assert check.trust_on_exhaust is False, "'handed off' when nothing was is the whole harm"
    assert "nothing was changed" in check.fallback


def test_the_graphs_output_check_reports_it_and_a_chat_with_no_such_claim_is_left_alone():
    state = {"messages": [HumanMessage(content="work the lead"), *_ran("log_lead_interaction"), AIMessage(content=REAL)], "citations": []}

    caught = graph_node_check_output(state, system_prompt="", tool_names=TOOLS, claims=CLAIMS)
    plain = graph_node_check_output(
        {"messages": [HumanMessage(content="hi"), AIMessage(content="Hello! How can I help with your leads today?")], "citations": []}, system_prompt="", tool_names=TOOLS, claims=CLAIMS
    )

    assert caught["output_findings"]["claimed_unrun"] == "Prepare a lead brief" and caught["last_retry_reason"] == "claimed_unrun"
    assert "claimed_unrun" not in plain["output_findings"]
    # A graph built before this existed, or a domain with no claims, runs the check on nothing.
    assert "claimed_unrun" not in graph_node_check_output(state, system_prompt="", tool_names=TOOLS)["output_findings"]


# --- a real graph -------------------------------------------------------------------------------------------------------------------------------------


async def test_a_false_report_is_sent_back_and_the_honest_answer_that_follows_is_what_is_shown():
    from app.agent.graph.build import GraphDeps
    from app.domains.sales.domain import SALES_DOMAIN_PLUGIN, SALES_MANIFEST
    from tests.agent.fakes import cfg, queue_llm
    from tests.ecorp import build_graph

    seen: list = []
    llm = queue_llm(AIMessage(content="I handed off the lead to a sales rep."), AIMessage(content="I have not handed it off: it needs an approver first."), seen=seen)
    graph = build_graph(GraphDeps(llm=llm), manifest=SALES_MANIFEST, domain=SALES_DOMAIN_PLUGIN)

    state = await graph.ainvoke({"messages": [HumanMessage(content="Priya wants a demo and a price. Hand her to a rep.")], "require_approval": False}, cfg())

    assert state["messages"][-1].content == "I have not handed it off: it needs an approver first."
    told = " ".join(str(m.content) for m in seen[-1])
    assert '"Hand a lead to a sales rep" was done, but no call of that tool ran' in told, "the second call was told what was wrong, by name"


async def test_a_model_that_keeps_saying_it_is_done_is_not_shown_saying_so():
    from app.agent.graph.build import GraphDeps
    from app.domains.sales.domain import SALES_DOMAIN_PLUGIN, SALES_MANIFEST
    from tests.agent.fakes import cfg, scripted_llm
    from tests.ecorp import build_graph

    graph = build_graph(
        GraphDeps(llm=scripted_llm(lambda _messages: AIMessage(content="I handed off the lead to a sales rep."))), manifest=SALES_MANIFEST, domain=SALES_DOMAIN_PLUGIN
    )

    state = await graph.ainvoke({"messages": [HumanMessage(content="Hand Priya to a rep.")], "require_approval": False}, cfg())

    assert "handed off" not in state["messages"][-1].content
    assert "nothing was changed" in state["messages"][-1].content
