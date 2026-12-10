"""The customer-facing support domain: `support-public` (docs/ACCESS_PATTERNS.md 171, 172; specs/036).

The same module as the team's `support` (one ticket store, one ticket table), a different agent: it talks to a customer, so it is built by exclusion. It has the published
knowledge base (`search_docs` bound to the documents tagged `support-public`, never an untagged one), its own skills (`app/domains/support-public/skills/`, data only), and four
ticket tools that reach only the caller's own tickets. It has no outward tool, no web, no sandbox, no mail, no memory, no subagent, and no autonomous mode: `build_graph` refuses
any of them (`app/agent/graph/audience.py`), and a golden test pins the tool list so a new one is a deliberate edit.

Who may open it is `app/core/domain_access.py`: any signed-in person of the tenant, which is the point. What it may read is the manifest's `knowledge_scope()`.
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
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import Policy
from app.domains.support.display import TOOL_DISPLAY as _SUPPORT_TOOL_DISPLAY
from app.domains.support.public_tools import PUBLIC_POLICY
from app.domains.support.public_tools import (
    TOOL_CAPABILITIES as _PUBLIC_TOOL_CAPABILITIES,
)
from app.domains.support.public_tools import TOOLS as _PUBLIC_TOOLS
from app.ports.outbound.domains import AgentManifest, DomainPlugin, ToolDisplay

NAME = "support-public"

_SKILL_SEARCH, _USE_SKILL = make_skill_tools(NAME)

# Only the documents tagged for this domain: an untagged one is the team's (a public scope never reads it).
_KNOWLEDGE = KnowledgeScope(domains=(NAME,), include_untagged=False)
_SEARCH_DOCS = make_search_docs(_KNOWLEDGE)

_REUSED_READ_ONLY_TOOLS = [_SEARCH_DOCS, _SKILL_SEARCH, _USE_SKILL, ask_clarification]

_DISPLAY: dict[str, ToolDisplay] = {
    **SHARED_TOOL_DISPLAY,
    **{name: _SUPPORT_TOOL_DISPLAY[name] for name in ("open_ticket", "check_ticket_status", "list_my_tickets", "add_ticket_comment")},
}

# The prompt and the skills are data, in a folder named for the domain like every other (`app/domains/<domain>/prompt.md`, `skills/`): the code is in this module's own package.
PUBLIC_SYSTEM_PROMPT = load_prompt(Path(__file__).resolve().parents[1] / NAME / "prompt.md")


@dataclass
class _SupportPublicDomainPlugin:
    def tools(self) -> list[BaseTool]:
        return skill_tools_first(_PUBLIC_TOOLS, _REUSED_READ_ONLY_TOOLS, None)

    def tool_capabilities(self) -> dict[str, str]:
        merged = dict(_PUBLIC_TOOL_CAPABILITIES)
        for name in ("search_docs", "skill_search", "use_skill", "ask_clarification"):
            merged[name] = SHARED_TOOL_CAPABILITIES[name]
        return merged

    def tool_display(self) -> dict[str, ToolDisplay]:
        return dict(_DISPLAY)

    def policy(self) -> Policy:
        return PUBLIC_POLICY


SUPPORT_PUBLIC_DOMAIN_PLUGIN: DomainPlugin = _SupportPublicDomainPlugin()

SUPPORT_PUBLIC_MANIFEST = AgentManifest(
    name=NAME,
    system_prompt=PUBLIC_SYSTEM_PROMPT,
    allowed_tools=tuple(t.name for t in SUPPORT_PUBLIC_DOMAIN_PLUGIN.tools()),
    # Nothing is auto-approvable for a customer, ever (constitution Principle II): `build_graph` refuses a non-empty list here.
    auto_approvable=(),
    display_name="Customer Help",
    description=(
        "Answers questions from Ecorp's published help pages and opens or follows up on your support tickets. It can't change your account or "
        "process a refund itself (no tool for that, by design): it opens a ticket so the support team can."
    ),
    icon="lifebuoy",
    suggest_followups=False,
    audience="public",
    knowledge_domains=(NAME,),
)
