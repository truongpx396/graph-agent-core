"""The web client's "Try asking" entries say which skill, subagents and tools a question exercises (web/src/features/workspace/suggestions.json). A person
tests the agent against those marks, so a renamed skill or tool must not leave a mark naming something the domain no longer has."""
import json
from pathlib import Path

from app.agent.tools.skill_catalog import load_skills
from app.agent.tools.subagent_catalog import load_subagents
from app.domains.registry import DOMAINS

SUGGESTIONS = json.loads((Path(__file__).resolve().parents[2] / "web/src/features/workspace/suggestions.json").read_text(encoding="utf-8"))


def unknown_names(suggestions: dict, skills: dict, subagents: dict, tools: dict) -> list[tuple[str, str]]:
    """`(domain, name)` for each skill, subagent or tool a domain's entries name and the domain does not have."""
    found = []
    for domain, entries in suggestions.items():
        for entry in entries:
            found += [(domain, name) for name in [entry.get("skill")] if name and domain not in (skills.get(name) or ())]
            found += [(domain, name) for name in entry.get("subagents", []) if domain not in (subagents.get(name) or ())]
            found += [(domain, name) for name in entry.get("tools", []) if name not in tools[domain]]
    return found


def _tools_of(domain: str) -> set[str]:
    manifest, plugin = DOMAINS[domain]
    return set(manifest.allowed_tools) or {tool.name for tool in plugin.tools()}


# The tools an entry never has to name. Any other tool a domain gains needs a question that asks for it.
NEEDS_NO_QUESTION = frozenset(
    {
        "skill_search", "use_skill", "run_subagent",  # shown as the entry's `skill` and `subagents` marks
        "ask_clarification",  # the model's own choice when a request is ambiguous
        "run_command_in_sandbox", "read_sandbox_file", "write_sandbox_file",  # the shell and file side of the sandbox `run_python_in_sandbox` shows
        "read_mail", "count_similar_mail",  # a system run reads a mail item by a reference only the watcher has (specs/033): a person has no way to ask for one
        "record_verdict",  # a step of the incident-report playbook (specs/037): a system run records its own verdict, and a person has no verdict to ask it to record
        "mail_week_overview", "list_repeat_senders", "mail_sender_history",  # the weekly mailbox review's reads (specs/033), refused to everyone but the runner and the domain's approvers
        "list_team_tickets",  # the team's view across requesters, refused to anyone but the runner and the domain's approvers: a button would be refused for everyone it is shown to
    }
)
# The skills only a system run follows: the server names one in the run's first message, and a person is never offered them as a question (specs/033).
SYSTEM_RUN_PLAYBOOKS = frozenset({"mail-customer-complaint", "mail-incident-report", "mail-inbound-lead", "mail-vendor-bank-change", "mail-vendor-question", "daily-bank-check", "payment-batch-screen"})
# The weekly review and its specialist work only for the runner and the domain's approvers (its tools refuse everyone else), so a button offered to every person would be refused for almost all of them
# (specs/033 "Scenario B"). An approver asks for it by name.
TEAM_ONLY_SKILLS = frozenset({"mail-weekly-review"})
TEAM_ONLY_SUBAGENTS = frozenset({"mail-sender-researcher"})


def never_asked(suggestions: dict, skills: dict, subagents: dict, tools: dict) -> list[tuple[str, str]]:
    """`(domain, name)` for each skill, subagent or tool a domain has and none of its entries names."""
    found = []
    for domain, entries in suggestions.items():
        for marked, has in (
            ({entry.get("skill") for entry in entries}, {name for name, domains in skills.items() if domain in (domains or ())} - SYSTEM_RUN_PLAYBOOKS - TEAM_ONLY_SKILLS),
            ({n for entry in entries for n in entry.get("subagents", [])}, {name for name, domains in subagents.items() if domain in (domains or ())} - TEAM_ONLY_SUBAGENTS),
            ({n for entry in entries for n in entry.get("tools", [])}, tools[domain] - NEEDS_NO_QUESTION),
        ):
            found += [(domain, name) for name in sorted(has - marked)]
    return found


def test_every_skill_subagent_and_tool_has_a_question_that_asks_for_it():
    """Real gap: no button loaded `sales-lead-qualification`, searched the web as sales or escalated an existing ticket."""
    skills = {name: record.domains for name, record in load_skills().items()}
    subagents = {name: record.domains for name, record in load_subagents().items()}

    assert never_asked(SUGGESTIONS, skills, subagents, {domain: _tools_of(domain) for domain in DOMAINS}) == []


def test_the_coverage_check_can_fail():
    suggestions = {"ops": [{"text": "q", "skill": "used", "tools": ["fetch"]}]}

    found = never_asked(suggestions, {"used": ("ops",), "unused": ("ops",)}, {"helper": ("ops",)}, {"ops": {"fetch", "post", "use_skill"}})

    assert found == [("ops", "unused"), ("ops", "helper"), ("ops", "post")]


def test_every_mark_names_something_its_domain_has():
    skills = {name: record.domains for name, record in load_skills().items()}
    subagents = {name: record.domains for name, record in load_subagents().items()}

    assert unknown_names(SUGGESTIONS, skills, subagents, {domain: _tools_of(domain) for domain in DOMAINS}) == []


def test_every_domain_has_questions_and_none_is_asked_twice():
    assert set(SUGGESTIONS) == set(DOMAINS)
    for domain, entries in SUGGESTIONS.items():
        texts = [entry["text"] for entry in entries]
        assert texts and len(texts) == len(set(texts)), domain


def test_the_check_can_fail():
    suggestions = {"ops": [{"text": "q", "skill": "gone", "subagents": ["other-domains"], "tools": ["fetch", "renamed"]}]}

    found = unknown_names(suggestions, {}, {"other-domains": ("sales",)}, {"ops": {"fetch"}})

    assert found == [("ops", "gone"), ("ops", "other-domains"), ("ops", "renamed")]
