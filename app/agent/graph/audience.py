"""What a domain built for customers may not be (docs/ACCESS_PATTERNS.md 172, constitution 5.1.0 Principle II).

Mandatory approval asks the conversation's owner, and in a customer-facing domain the owner is the customer. That is right for a write that stays in the customer's own
scope, the way a person submits a form: opening a ticket of their own, adding to it. It is wrong for anything that costs the operator or reaches outside: a customer must never
be the one who approves a crawl, a sandbox run, a web search, a post to the team's channel. Those need a person of the team, and a conversation with a customer has none
in it, so a customer-facing domain simply does not have them. Refused when the graph is built, so the mistake is a failed start and not a reviewer's catch.

Three rules, each a check on the manifest and the tools it exposes:

1. no `outward` tool (one missing from the capability mapping counts as `outward`, as everywhere);
2. no `auto_approvable` tool: autonomous mode is for a person of this deployment asking, never a customer;
3. its `search_docs` is the one bound to its own manifest's knowledge scope, so what it quotes is what was published for it, never the whole tenant's.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from langchain_core.tools import BaseTool

from app.agent.graph.loop_guards import tool_capability
from app.agent.tools.builtin import KNOWLEDGE_SCOPE_KEY
from app.ports.outbound.domains import AgentManifest


def check_audience(manifest: AgentManifest, tools: Sequence[BaseTool], capabilities: Mapping[str, str]) -> None:
    """Raises `ValueError` listing every way a customer-facing manifest breaks the rules; a staff manifest is not checked here."""
    if manifest.audience != "public":
        return
    problems: list[str] = []
    outward = sorted(t.name for t in tools if tool_capability(t.name, capabilities) == "outward")
    if outward:
        problems.append(f"it lists outward tools: {', '.join(outward)}")
    if manifest.auto_approvable:
        problems.append(f"it lists auto_approvable tools: {', '.join(manifest.auto_approvable)}")
    scope = manifest.knowledge_scope()
    if scope.include_untagged:
        problems.append("its knowledge scope reads untagged documents")
    for t in tools:
        if t.name == "search_docs" and (t.metadata or {}).get(KNOWLEDGE_SCOPE_KEY) != scope:
            problems.append("its search_docs is not bound to its own knowledge scope")
    if problems:
        raise ValueError(f"domain {manifest.name!r} is built for customers and may not: " + "; ".join(problems))
