"""The runtime card (specs/025, pattern 123): what this deployment offers, so a client or a platform never hardcodes it.

Static facts about the code that is running, built from the domain catalog and each domain's own tool declarations. Capabilities that do not
exist are listed as false: a client that is not told assumes.
"""
from collections.abc import Callable
from typing import Any

from app.agent.graph.autonomy import auto_approvable_tools
from app.agent.graph.loop_guards import tool_capability
from app.agent.graph.tool_display import label_of
from app.core.config import AUTO_APPROVE_TOOLS, settings
from app.core.memory_suggestions import suggested_in
from app.ports.outbound.domains import domain_catalog

RUNTIME_NAME = "graph-agent-core"

CAPABILITIES: dict[str, Any] = {
    "streaming": "sse",
    "resume_stream": True,
    "sessions": True,
    # `auto_approve` is filled by `runtime_card`: true only when the operator turned autonomous mode on for some tool (pattern 134). No mode
    # ever approves an `outward` call (constitution Principle II).
    "approvals": {"required_for": ["mutating", "outward"], "modes": ["read_only", "require_approval"], "auto_approve": False},
    "cancel": True,
    "steer": False,
    "queued_followups": False,
    "images": True,
    "citations": True,
    "usage": True,
    "idempotency": ["replay_key"],
}


def _agent(name: str) -> dict[str, Any]:
    manifest, plugin = domain_catalog.get().resolve(name)
    capabilities, display = plugin.tool_capabilities(), plugin.tool_display()
    names = [tool.name for tool in plugin.tools() if not manifest.allowed_tools or tool.name in manifest.allowed_tools]
    # What an autonomous turn runs without asking, so a client offers the mode only where there is something to it.
    automatic = auto_approvable_tools(manifest.auto_approvable, capabilities, frozenset(names), AUTO_APPROVE_TOOLS)
    return {
        "id": name,
        "display_name": manifest.display_name or name.capitalize(),
        "description": manifest.description,
        "icon": manifest.icon or None,
        "audience": manifest.audience,
        "suggests_memories": suggested_in(name, manifest.audience, settings),
        "tools": [
            {"name": tool, "label": label_of(tool, display), "tier": tool_capability(tool, capabilities), "auto_approve": tool in automatic} for tool in names
        ],
    }


def runtime_card(
    *, version: str, api: str, auth_mode: str, may_open: Callable[[str], bool] | None = None, enabled: Callable[[str], bool] | None = None
) -> dict[str, Any]:
    """`may_open` takes a domain's audience and says whether the caller may open it (pattern 172): a customer's card lists the customer-facing agents and none of the team's. `enabled` takes a
    domain's name and says whether this deployment shows it at all (`ENABLED_DOMAINS`, pattern 173)."""
    agents = [
        agent
        for agent in (_agent(name) for name in domain_catalog.get().names() if enabled is None or enabled(name))
        if may_open is None or may_open(agent["audience"])
    ]
    automatic = any(tool["auto_approve"] for agent in agents for tool in agent["tools"])
    return {
        "runtime": RUNTIME_NAME,
        "version": version,
        "api": api,
        "agents": agents,
        "capabilities": {**CAPABILITIES, "approvals": {**CAPABILITIES["approvals"], "auto_approve": automatic}},
        "auth": {"mode": auth_mode, "door": auth_mode == "identity"},
    }
