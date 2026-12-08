"""A playbook's progress in a conversation (docs/CHANNEL_PATTERNS.md 166): its numbered steps, read from the skill on disk, and what the tool calls so far
show of each. A step is done only when a tool it names RAN: a declined call, one refused before it ran, or one that failed is not."""
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph.messages import NOT_RUN, REJECTED_BY_REVIEWER, reject_tool_calls
from app.agent.runtime import playbook
from app.agent.runtime.playbook import Step, playbook_progress, playbook_steps
from app.agent.tools import skill_catalog
from app.agent.tools.skill_catalog import SkillRecord
from app.core.system_runs import first_message

BODY = """# Mail: complaint

A system run opened this.

1. **Read it.** Call `read_mail` with the reference.
2. Read the checks before the message. They are facts, e.g. a
   failed sender check:
   - if `hostile`, stop.
3. Call `count_similar_mail`. Several in a day
   is a pattern.

4. Decide: `add_ticket_comment` on a tracked one, else `create_ticket`.

You have no tool that sends anything. `escalate_to_human` is not a step.
"""
TOOLS = {name: name.replace("_", " ").capitalize() for name in ("read_mail", "count_similar_mail", "add_ticket_comment", "create_ticket", "escalate_to_human")}


def _call(tool, call_id, **args):
    return {"name": tool, "args": args, "id": call_id, "type": "tool_call"}


def _ran(tool, call_id, **args):
    return [AIMessage(content="", tool_calls=[_call(tool, call_id, **args)]), ToolMessage(content="ok", tool_call_id=call_id, name=tool)]


@pytest.fixture(autouse=True)
def catalog(monkeypatch):
    records = {
        "mail-complaint": SkillRecord(name="mail-complaint", description="d", body=BODY, domains=("support",), path=Path("a")),
        "tier1-triage": SkillRecord(name="tier1-triage", description="d", body="1. Call `create_ticket`.\n", domains=("support",), path=Path("b")),
        "sales-thing": SkillRecord(name="sales-thing", description="d", body="1. Call `read_mail`.\n", domains=("sales",), path=Path("c")),
    }
    monkeypatch.setattr(skill_catalog, "get_skills", lambda: records)


def _progress(messages, *, system_run=True, pending=None, in_flight=False):
    return playbook_progress(messages, domain="support", system_run=system_run, pending=pending, in_flight=in_flight, tools=TOOLS)


OPENING = HumanMessage(content=first_message("mail-complaint", "m1", ("needs_reply",)))


def test_the_steps_are_the_numbered_list_with_the_domains_tools_each_names():
    assert playbook_steps(BODY, list(TOOLS)) == [
        Step("Read it", ("read_mail",)),
        Step("Read the checks before the message", ()),  # `hostile` is a word, not a tool
        Step("Call count_similar_mail", ("count_similar_mail",)),
        Step("Decide", ("add_ticket_comment", "create_ticket")),  # a lead that ends in a colon is the title
    ], "the paragraph at the margin ends the list: its tool is no step's"


def test_a_first_sentence_that_wraps_onto_the_next_line_is_one_title():
    steps = playbook_steps("1. If the request is ambiguous (it could mean\n   two things), ask. Then wait.\n", [])

    assert steps[0].title == "If the request is ambiguous (it could mean two things), ask"


def test_every_real_playbook_has_steps():
    """A skill whose list the parser cannot read would show an empty panel: every SKILL.md on disk must give at least two steps."""
    real = skill_catalog.load_skills()
    assert real, "no skills on disk"
    empty = [name for name, record in real.items() if len(playbook_steps(record.body, [])) < 2]
    assert empty == []


def test_a_run_that_loaded_another_skill_shows_its_own_playbook_and_says_so():
    messages = [OPENING, *_ran("use_skill", "u1", name="tier1-triage"), *_ran("read_mail", "c1", ref="m1"), AIMessage(content="Done.")]

    progress = _progress(messages)

    assert progress is not None
    assert (progress["skill"], progress["loaded"], progress["also_loaded"], progress["phase"]) == ("mail-complaint", False, ["tier1-triage"], "ended")
    assert [step["status"] for step in progress["steps"]] == ["done", "untracked", "skipped", "skipped"]
    assert progress["steps"][0]["tools"] == [{"name": "read_mail", "label": "Read mail"}]


def test_a_step_in_the_pause_is_waiting_and_the_rest_are_not_yet():
    messages = [OPENING, *_ran("use_skill", "u1", name="mail-complaint"), *_ran("read_mail", "c1"), AIMessage(content="", tool_calls=[_call("create_ticket", "c2")])]

    progress = _progress(messages, pending={"create_ticket"})

    assert progress is not None and (progress["loaded"], progress["phase"]) == (True, "waiting")
    assert [step["status"] for step in progress["steps"]] == ["done", "untracked", "todo", "waiting"]


def test_a_declined_call_is_declined_and_a_call_refused_before_it_ran_or_failed_is_not_done():
    ask = AIMessage(content="", tool_calls=[_call("create_ticket", "c2"), _call("count_similar_mail", "c3"), _call("read_mail", "c4")])
    declined = reject_tool_calls([_call("create_ticket", "c2")], REJECTED_BY_REVIEWER)
    refused = reject_tool_calls([_call("count_similar_mail", "c3")], "Too many tool calls at once.")
    failed = ToolMessage(content="Error: timed out", tool_call_id="c4", name="read_mail", status="error")
    messages = [OPENING, ask, *declined, *refused, failed]

    progress = _progress(messages, in_flight=True)

    assert progress is not None and progress["phase"] == "running"
    assert [step["status"] for step in progress["steps"]] == ["todo", "untracked", "todo", "declined"]
    assert declined[0].artifact == refused[0].artifact == NOT_RUN


def test_a_decline_written_before_the_marker_existed_is_still_read_as_one():
    messages = [OPENING, AIMessage(content="", tool_calls=[_call("create_ticket", "c2")]), ToolMessage(content=REJECTED_BY_REVIEWER, tool_call_id="c2", name="create_ticket")]

    progress = _progress(messages)

    assert progress is not None and progress["steps"][3]["status"] == "declined"
    assert progress["phase"] == "stopped", "it ended on no answer"


def test_a_chat_follows_the_last_skill_it_loaded_counted_from_that_turn():
    messages = [
        HumanMessage(content="read m0"),
        *_ran("read_mail", "c0"),  # an earlier turn's call: not this playbook's
        AIMessage(content="Read."),
        HumanMessage(content="work this complaint"),
        *_ran("use_skill", "u1", name="mail-complaint"),
        *_ran("count_similar_mail", "c1"),
        AIMessage(content="Done."),
    ]

    progress = _progress(messages, system_run=False)

    assert progress is not None and progress["skill"] == "mail-complaint"
    assert [step["status"] for step in progress["steps"]] == ["skipped", "untracked", "done", "skipped"]


@pytest.mark.parametrize(
    "messages",
    [
        [HumanMessage(content="hello"), AIMessage(content="Hi.")],  # no skill
        [HumanMessage(content="x"), *_ran("use_skill", "u1", name="sales-thing")],  # another domain's: it loaded nothing here
        [HumanMessage(content="x"), AIMessage(content="", tool_calls=[_call("use_skill", "u1", name="mail-complaint")]), *reject_tool_calls([_call("use_skill", "u1")], "no")],
    ],
)
def test_a_conversation_that_follows_no_playbook_has_none(messages):
    assert _progress(messages, system_run=False) is None


def test_the_domain_tools_are_the_runtime_cards(monkeypatch):
    """The labels a person sees are the ones the runtime card lists for the domain's tools."""
    from app.agent.runtime import discovery

    card = {tool["name"]: tool["label"] for tool in discovery._agent("support")["tools"]}

    assert playbook._domain_tools("support") == card
