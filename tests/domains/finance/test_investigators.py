"""The finance investigators (app/domains/finance/subagents/, docs/TOOL_PATTERNS.md 197): two specialists the main agent sends out in parallel, each with the read-only tools its AGENT.md names, held to the domain's
rule for figures, and a web search that always waits for a person.

What a specialist says is the model's; what is held here is the wiring: that each loads, gets exactly the tools it declares and none that writes or reaches out, that the domain's flag reaches the nested run,
and that the playbooks name real investigators."""
from pathlib import Path

import pytest

from app.agent.tools import run_subagent as subagent_tools
from app.agent.tools.run_subagent import build_subagent_registry
from app.agent.tools.subagent_catalog import load_subagents
from app.core.knowledge_scope import KnowledgeScope
from app.domains.finance.domain import FINANCE_DOMAIN_PLUGIN, FINANCE_MANIFEST
from tests.domains.finance.conftest import CONFIG

DOMAINS_DIR = Path(__file__).resolve().parents[3] / "app" / "domains"
SKILLS = DOMAINS_DIR / "finance" / "skills"


def _registry():
    tools = FINANCE_DOMAIN_PLUGIN.tools()
    return build_subagent_registry(frozenset(t.name for t in tools), FINANCE_DOMAIN_PLUGIN.tool_capabilities(), domain="finance")


def test_the_two_investigators_load_and_each_gets_exactly_the_read_only_tools_it_declares():
    registry = _registry()

    assert sorted(registry) == ["exception-investigator", "vendor-change-investigator"]
    assert registry["vendor-change-investigator"][1] == ("read_mail", "count_similar_mail", "search_docs")
    assert registry["exception-investigator"][1] == ("list_exceptions", "vendor_position", "search_docs")
    capabilities = FINANCE_DOMAIN_PLUGIN.tool_capabilities()
    assert {capabilities[name] for _, names in registry.values() for name in names} == {"read_only"}, "a specialist never writes and never reaches out: the web is the main agent's, behind a person"


def test_no_investigator_is_declared_with_a_tool_that_writes_or_reaches_the_web():
    for record in load_subagents(DOMAINS_DIR).values():
        if record.domains == ("finance",):
            assert not {"hold_payment", "release_hold", "record_callback", "web_search", "read_vendor_page"} & set(record.tools), record.name


def test_the_web_is_the_main_agents_and_every_call_to_it_waits_for_a_person():
    capabilities = FINANCE_DOMAIN_PLUGIN.tool_capabilities()

    assert capabilities["web_search"] == capabilities["read_vendor_page"] == "outward"
    assert capabilities["run_subagent"] == "read_only" and capabilities["search_docs"] == "read_only"
    assert {"web_search", "read_vendor_page", "run_subagent", "search_docs"} <= set(FINANCE_MANIFEST.allowed_tools)
    assert FINANCE_MANIFEST.prefetch == "never", "a figure the answer quotes from a document must be a tool result (pattern 180), so documents are read by a tool"


async def test_the_domains_run_subagent_hands_the_nested_run_the_figure_rule_and_the_finance_documents(monkeypatch):
    seen = {}

    async def fake_impl(name, task, config, **kwargs):
        seen.update(name=name, **kwargs)
        return subagent_tools.SubagentResult("a short report", 10, 0.001)

    monkeypatch.setattr(subagent_tools, "run_subagent_impl", fake_impl)
    tool = next(t for t in FINANCE_DOMAIN_PLUGIN.tools() if t.name == "run_subagent")

    await tool.ainvoke({"name": "run_subagent", "args": {"subagent_name": "exception-investigator", "task": "line B0093, 2026-11-01 to 2026-11-30"}, "id": "c1", "type": "tool_call"}, config=CONFIG)

    assert seen["name"] == "exception-investigator" and seen["domain"] == "finance"
    assert seen["numbers_from_tools"] is True, "a specialist's report is read by the main agent as a tool result: its figures must be its own tools'"
    assert seen["knowledge"] == KnowledgeScope(domains=("finance",)) == FINANCE_MANIFEST.knowledge_scope()


@pytest.mark.parametrize(("skill", "investigators"), [("mail-vendor-bank-change", {"vendor-change-investigator"}), ("daily-bank-check", {"exception-investigator"})])
def test_a_playbook_that_sends_an_investigator_out_names_a_real_one(skill, investigators):
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")

    assert all(f"`{name}`" in text for name in investigators) and "run_subagent" in text
    assert investigators <= set(_registry())
