"""`make_domain_subagent_tool`: builds a domain's `run_subagent` tool. Every domain, Ecorp
included, calls it once at import. The menu, the read-only tool resolution and the nested run itself
(`build_subagent_registry`, `run_subagent_impl`, the compiled-graph cache) are in
`app/agent/tools/run_subagent.py`.
"""
from collections.abc import Mapping
from enum import Enum
from typing import Annotated, Any

from langchain_core.messages import ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from langgraph.types import Command
from pydantic import BaseModel, Field, field_validator

from app.agent.tools import run_subagent as subagent_tools_module
from app.agent.tools.run_subagent import build_subagent_registry
from app.core.knowledge_scope import KnowledgeScope
from app.core.untrusted import frame_untrusted
from app.ports.outbound.domains import ToolDisplay


def make_domain_subagent_tool(
    domain: str,
    all_tools: list[BaseTool],
    tool_capabilities: Mapping[str, str],
    *,
    tool_display: Mapping[str, ToolDisplay] | None = None,
    knowledge: KnowledgeScope | None = None,
    numbers_from_tools: bool = False,
) -> BaseTool | None:
    """Builds a `run_subagent` tool scoped to `domain` — same closed-enum
    menu, `RunSubagentArgs` shape, and mandatory read_only-only resolution
    (`_resolve_subagent_tools`) as the Ecorp-level construction, but
    resolved against `all_tools`/`tool_capabilities` (the CALLING domain's
    own tool universe) and filtered to subagents actually declared for
    `domain`, the one whose folder holds them (app/agent/tools/subagent_catalog.py).

    Returns `None` if the filtered registry is empty — a domain with no
    bundled subagent gets no `run_subagent` tool at all, never one offering
    an empty menu (a `SubagentName`-style enum needs at least one real
    member).

    Each call builds a genuinely NEW closure (its own Enum class, `Args`
    schema, tool object). Meant to be called ONCE, at each domain module's
    own import time.

    `knowledge` is the domain's `AgentManifest.knowledge_scope()` when it is not just its own name (support also reads what was published for customers): a specialist's
    pre-fetch reads the same documents as the domain that delegated to it (pattern 171).

    `numbers_from_tools` is the domain's `AgentManifest.numbers_from_tools` (pattern 180): a specialist of such a domain is held to the same rule, so a figure in what it reports back is one of ITS
    tools' results. The parent's check reads a specialist's report as a tool result, so without this a number the specialist made up would reach the parent already "grounded" (pattern 197).
    """
    all_tool_names = frozenset(t.name for t in all_tools)
    registry = build_subagent_registry(all_tool_names, tool_capabilities, domain=domain)
    if not registry:
        return None

    tools_by_name = {t.name: t for t in all_tools}
    display = dict(tool_display or {})  # so a call made inside a subagent is named for the person like any other

    # A per-domain Enum TYPE, not just distinct member values — reusing
    # SubagentName would mix this domain's menu with Ecorp's, and two
    # domains sharing one Enum class breaks the moment their registries diverge.
    domain_subagent_name = Enum(  # type: ignore[misc]
        f"SubagentName_{domain}", {name: name for name in sorted(registry)}, type=str
    )

    menu = "\n".join(
        f"- {name}: {record.description}" for name, (record, _tools) in sorted(registry.items())
    )

    class _RunSubagentArgs(BaseModel):
        subagent_name: domain_subagent_name = Field(
            ..., description=f"Which subagent to delegate to. Options:\n{menu}"
        )
        task: str = Field(
            ...,
            description="The self-contained task to delegate. The subagent has NO "
            "access to this conversation's history, so include everything it needs "
            "to know in this one description.",
        )
        # See RunSubagentArgs's identical field above for why this must be
        # declared on the schema itself, not just the wrapper function below.
        tool_call_id: Annotated[str, InjectedToolCallId]

        @field_validator("task")
        @classmethod
        def _not_blank(cls, v: str) -> str:
            if not v.strip():
                raise ValueError("task must not be empty")
            return v

    @tool(args_schema=_RunSubagentArgs)
    async def run_subagent(
        subagent_name: domain_subagent_name,
        task: str,
        config: RunnableConfig,
        tool_call_id: Annotated[str, InjectedToolCallId],
    ) -> Command[Any]:
        """Delegate a self-contained task to a specialized subagent running in
        its own isolated context — it does NOT see this conversation's
        history, only the `task` description you give it, so describe
        everything it needs to know. Use this to keep a multi-step lookup's
        intermediate steps out of the main conversation, or when a task
        matches a subagent's specific focus better than doing it yourself.
        Every subagent is restricted to read_only tools, so calling this
        never needs human approval."""
        # Read as subagent_tools_module.run_subagent_impl, not a bare
        # imported name — tests/agent/tools/test_tools.py does
        # monkeypatch.setattr(subagent_tools, "run_subagent_impl", ...), and
        # a bare name would bind to the original function permanently at
        # import time, silently defeating the monkeypatch.
        result = await subagent_tools_module.run_subagent_impl(
            subagent_name.value,
            task,
            config,
            domain=domain,
            registry=registry,
            tools_by_name=tools_by_name,
            display=display,
            use_cache=True,
            parent_call_id=tool_call_id,
            knowledge=knowledge,
            numbers_from_tools=numbers_from_tools,
        )
        return Command(
            update={
                # A specialist reads documents and records, so what it reports back is framed like what it read.
                "messages": [ToolMessage(content=frame_untrusted(result.answer), tool_call_id=tool_call_id)],
                "subagent_spend": [(result.total_tokens, result.total_cost_usd)],
                "turn_usage": list(result.usage),
            }
        )

    return run_subagent
