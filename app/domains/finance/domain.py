"""The finance domain: the payment-control assistant (docs/FINANCE_CONTROL.md).

It reads a tenant's ledger and payment batches, every day, and tells a bookkeeper what is safe to pay, what the bank shows was paid, and what needs a person. The rules that match a line to an invoice are code (`app/domains/finance/rules/reconciliation.py`); the
model picks a tool, quotes what it returns and explains the exceptions. Its three writes (`hold_payment`, `release_hold`, `record_callback`, `action_tools.py`) only record a decision a person approved;
it searches the firm's own documents with a tool, `search_docs`, and not a pre-fetch: `prefetch="never"` means no retrieval runs before the model, because every fact it may state is in a tool's result. Its only outward tools
are `web_search` and `read_vendor_page`, each waiting for a person. It sends two investigators out (`subagents/`, `run_subagent`), held to the same rule for figures. Reuses `skill_search`/`use_skill` (`make_skill_tools("finance")`) and `ask_clarification`.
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
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import Policy
from app.domains.finance.action_tools import ACTION_TOOL_CAPABILITIES, ACTION_TOOLS
from app.domains.finance.display import TOOL_DISPLAY as _FINANCE_TOOL_DISPLAY
from app.domains.finance.tools import FINANCE_POLICY
from app.domains.finance.tools import TOOL_CAPABILITIES as _FINANCE_TOOL_CAPABILITIES
from app.domains.finance.tools import TOOLS as _FINANCE_READS
from app.domains.shared.display import MAIL_DISPLAY, WEB_SEARCH_DISPLAY
from app.ports.outbound.domains import AgentManifest, DomainPlugin, ToolDisplay

_SKILL_SEARCH, _USE_SKILL = make_skill_tools("finance")

# The firm's own documents (its payment policy, a client's engagement letter, an insurer's conditions, a vendor's contract), tagged `finance` or untagged: the same scope the manifest below declares
# (`AgentManifest.knowledge_scope()`), and a test holds the tool to it. It is a TOOL and not a pre-fetch because a figure the answer quotes from a document must be a tool result (pattern 180).
_SEARCH_DOCS = make_search_docs(KnowledgeScope(domains=("finance",)))

_FINANCE_TOOLS = [*_FINANCE_READS, *ACTION_TOOLS]

_REUSED_READ_ONLY_TOOLS = [_SEARCH_DOCS, _SKILL_SEARCH, _USE_SKILL, ask_clarification]

_DISPLAY: dict[str, ToolDisplay] = {**SHARED_TOOL_DISPLAY, **MAIL_DISPLAY, **WEB_SEARCH_DISPLAY, **_FINANCE_TOOL_DISPLAY}

_CAPABILITIES = {**_FINANCE_TOOL_CAPABILITIES, **ACTION_TOOL_CAPABILITIES, **{n: SHARED_TOOL_CAPABILITIES[n] for n in ("search_docs", "skill_search", "use_skill", "ask_clarification")}}

# The investigators (`subagents/`): each runs in its own context with the read-only tools its AGENT.md names, and reports back what its own tools returned. `numbers_from_tools` holds a specialist to the
# domain's rule for figures too (pattern 197): its report is read by the main agent as a tool result.
_RUN_SUBAGENT = make_domain_subagent_tool(
    domain="finance",
    all_tools=[*_FINANCE_TOOLS, *_REUSED_READ_ONLY_TOOLS],
    tool_capabilities=_CAPABILITIES,
    tool_display=_DISPLAY,
    knowledge=KnowledgeScope(domains=("finance",)),
    numbers_from_tools=True,
)

FINANCE_SYSTEM_PROMPT = load_prompt(Path(__file__).with_name("prompt.md"))


@dataclass
class _FinanceDomainPlugin:
    def tools(self) -> list[BaseTool]:
        return skill_tools_first(_FINANCE_TOOLS, _REUSED_READ_ONLY_TOOLS, _RUN_SUBAGENT)

    def tool_capabilities(self) -> dict[str, str]:
        merged = dict(_CAPABILITIES)
        if _RUN_SUBAGENT is not None:
            merged["run_subagent"] = SHARED_TOOL_CAPABILITIES["run_subagent"]
        return merged

    def tool_display(self) -> dict[str, ToolDisplay]:
        return dict(_DISPLAY)

    def policy(self) -> Policy:
        return FINANCE_POLICY


FINANCE_DOMAIN_PLUGIN: DomainPlugin = _FinanceDomainPlugin()

FINANCE_MANIFEST = AgentManifest(
    name="finance",
    system_prompt=FINANCE_SYSTEM_PROMPT,
    allowed_tools=tuple(t.name for t in FINANCE_DOMAIN_PLUGIN.tools()),
    display_name="Finance / Payment control",
    description=(
        "Checks the tenant's payments every day: screens a payment batch before it goes to the bank (a held or already-paid invoice, an unknown payee, an account that is not the one last paid), "
        "holds an invoice whose vendor asked by email to be paid elsewhere, and reads the bank lines against the ERP's invoices: what matched, what was paid short or in parts (with the likely reason, as a hint), "
        "what was paid twice, and what no rule could place. Every figure and every verdict is computed by code and quoted from a tool. It can hold an invoice's payment or lift a hold, each only after a person approves; it cannot pay, post to the ERP or contact a vendor."
    ),
    icon="calculator",
    # Every fact it may state is in a tool's result, so nothing is retrieved before the model runs, and an answer is not followed by a second model call for follow-up chips.
    prefetch="never",
    # Money: a figure in an answer must be one a tool returned (pattern 180). The model quotes; the ledger's rules compute.
    numbers_from_tools=True,
    suggest_followups=False,
)
