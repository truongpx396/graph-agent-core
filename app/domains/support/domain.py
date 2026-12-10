"""The support-copilot domain: a Tier-1 customer-facing agent, deployed
behind a chat gateway (app/adapters/inbound/channels/telegram/bot.py's AGENT_DOMAIN), with
SANDBOXED tool access — just the knowledge base plus the ticket system.

`tools()` reuses `search_docs`/`ask_clarification` from app/agent/tools/builtin.py
as-is rather than reimplementing retrieval. `skill_search`/`use_skill` are
this domain's own pair (`make_skill_tools("support")`), so a
`SKILL.md` in support/skills/ stays scoped to this domain.
`SUPPORT_MANIFEST.allowed_tools` is exactly those four plus this domain's
five ticket tools — deliberately excluding
calculator/add_note/remember/query_employees: a Tier-1 support bot has no
legitimate reason for arbitrary arithmetic, writing to the shared
knowledge base, remembering cross-session facts, or looking up employees.
That omission (not a Policy check) is literally what "sandboxed" means
here — `build_graph()`'s `ToolNode` only ever knows the tools this list
names (pattern 23).
"""
from dataclasses import dataclass
from pathlib import Path

from langchain_core.tools import BaseTool

from app.agent.tools.builtin import (
    SHARED_TOOL_CAPABILITIES,
    ask_clarification,
    make_search_docs,
    make_skill_tools,
    skill_tools_first,
)
from app.agent.tools.display import SHARED_TOOL_DISPLAY
from app.agent.tools.prompt_files import load_prompt
from app.agent.tools.run_subagent_domain import make_domain_subagent_tool
from app.core.config import settings
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import Policy
from app.domains.shared.display import MAIL_DISPLAY, SANDBOX_DISPLAY, WEB_SEARCH_DISPLAY
from app.domains.support.display import TOOL_DISPLAY as _SUPPORT_TOOL_DISPLAY
from app.domains.support.tools import SUPPORT_POLICY
from app.domains.support.tools import TOOL_CAPABILITIES as _SUPPORT_TOOL_CAPABILITIES
from app.domains.support.tools import TOOLS as _SUPPORT_TOOLS
from app.ports.outbound.domains import AgentManifest, DomainPlugin, ToolDisplay

_SKILL_SEARCH, _USE_SKILL = make_skill_tools("support")

# The team that answers a customer's escalation reads the pages the customer's agent quoted (`SUPPORT_SEES_PUBLIC_KNOWLEDGE`, default on, pattern 171). It is also what the
# manifest below declares as `knowledge_domains`, and a test holds the tool to the manifest.
KNOWLEDGE_DOMAINS = ("support", "support-public") if settings.support_sees_public_knowledge else ("support",)
_KNOWLEDGE = KnowledgeScope(domains=KNOWLEDGE_DOMAINS)
_SEARCH_DOCS = make_search_docs(_KNOWLEDGE)

_REUSED_READ_ONLY_TOOLS = [_SEARCH_DOCS, _SKILL_SEARCH, _USE_SKILL, ask_clarification]

_DISPLAY: dict[str, ToolDisplay] = {**SHARED_TOOL_DISPLAY, **WEB_SEARCH_DISPLAY, **MAIL_DISPLAY, **SANDBOX_DISPLAY, **_SUPPORT_TOOL_DISPLAY}

_RUN_SUBAGENT = make_domain_subagent_tool(
    domain="support",
    all_tools=list(_SUPPORT_TOOLS) + _REUSED_READ_ONLY_TOOLS,
    tool_capabilities={
        **_SUPPORT_TOOL_CAPABILITIES,
        "search_docs": SHARED_TOOL_CAPABILITIES["search_docs"],
        "skill_search": SHARED_TOOL_CAPABILITIES["skill_search"],
        "use_skill": SHARED_TOOL_CAPABILITIES["use_skill"],
        "ask_clarification": SHARED_TOOL_CAPABILITIES["ask_clarification"],
    },
    tool_display=_DISPLAY,
    knowledge=_KNOWLEDGE,
)
# None unless support/subagents/ holds an AGENT.md —
# see make_domain_subagent_tool's own docstring for why an empty menu means
# "don't expose the tool at all" rather than a real, empty-choice tool.

SUPPORT_SYSTEM_PROMPT = load_prompt(Path(__file__).with_name("prompt.md"))


@dataclass
class _SupportDomainPlugin:
    def tools(self) -> list[BaseTool]:
        return skill_tools_first(_SUPPORT_TOOLS, _REUSED_READ_ONLY_TOOLS, _RUN_SUBAGENT)

    def tool_capabilities(self) -> dict[str, str]:
        merged = dict(_SUPPORT_TOOL_CAPABILITIES)
        for name in ("search_docs", "skill_search", "use_skill", "ask_clarification"):
            merged[name] = SHARED_TOOL_CAPABILITIES[name]
        if _RUN_SUBAGENT is not None:
            merged["run_subagent"] = SHARED_TOOL_CAPABILITIES["run_subagent"]
        return merged

    def tool_display(self) -> dict[str, ToolDisplay]:
        return dict(_DISPLAY)

    def policy(self) -> Policy:
        return SUPPORT_POLICY


SUPPORT_DOMAIN_PLUGIN: DomainPlugin = _SupportDomainPlugin()

SUPPORT_MANIFEST = AgentManifest(
    name="support",
    system_prompt=SUPPORT_SYSTEM_PROMPT,
    allowed_tools=tuple(t.name for t in SUPPORT_DOMAIN_PLUGIN.tools()),
    # A comment is a new row on a ticket of the caller's tenant, read back framed. Not `create_ticket`: with `escalation_reason` it notifies the team.
    auto_approvable=("add_ticket_comment",),
    display_name="Tier-1 Support Copilot",
    description=(
        "Answers from the knowledge base and manages support tickets — opens one, checks status, adds a follow-up comment, lists yours. Can read a "
        "customer-linked third-party page live (never adds it to the knowledge base). Can't process a refund or change your account itself (no tool "
        "for that, by design) — escalates those to a human agent instead of guessing."
    ),
    icon="lifebuoy",
    knowledge_domains=KNOWLEDGE_DOMAINS,
    # Answers here usually end in an action, not a reading list: no second model call for follow-up chips on every cited answer (R30).
    suggest_followups=False,
)
