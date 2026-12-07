"""Runs turns of any domain's real graph against a `World`, with a real model behind the eval gateway, and says what happened.

The graph is the production one (`build_graph`, the domain's manifest, prompt and tools, the real pre-fetch over the world's knowledge base).
What differs, and why: model routing and follow-up suggestions are off, so every answer is the target alias's and no call is spent on
suggestions nobody grades; a delegated specialist runs on the same gateway.

A turn that could not run properly raises `HarnessError` instead of being graded: a tool that failed or refused means the harness or the app
is broken, and a score for that answer would say nothing about the model.
"""
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.rate_limiters import BaseRateLimiter
from langgraph.types import Command

from app.agent.graph import build as graph_build
from app.agent.graph import model_route
from app.agent.graph.messages import current_turn_messages
from app.agent.graph.utils import make_llm
from app.agent.tools import builtin, run_subagent
from app.core.config import CHAT_MODEL
from app.core.tool_runtime import NO_CTX_REFUSAL
from app.domains.registry import DOMAINS
from tests.deepeval.world import PRINCIPAL, TENANT

CTX = {"tenant": TENANT, "principal": PRINCIPAL, "claims": {}}
_MAX_APPROVAL_ROUNDS = 8
# What `friendly_tool_error` writes for arguments the tool's schema rejected: the model's mistake, and a finding. Every other failure is ours.
_BAD_ARGUMENTS = "Tool failed (ValidationError"


class HarnessError(RuntimeError):
    """The turn did not run as a real one would, so there is nothing to grade."""


@dataclass(frozen=True)
class Target:
    """The model under test: a gateway alias, and where the gateway is."""

    base_url: str
    api_key: str
    alias: str
    rate_limiter: BaseRateLimiter | None = None

    def llm(self, tools: list[Any], *, model: str | None = None) -> Any:
        llm = make_llm(tools, model=model or self.alias, base_url=self.base_url, api_key=self.api_key)
        if self.rate_limiter is not None:
            llm.bound.rate_limiter = self.rate_limiter
        return llm


def pin_graph_settings(monkeypatch: Any, target: Any) -> None:
    """What a developer's `.env` must not change about a case, and the subagents' client (they build their own, from `make_llm`)."""
    monkeypatch.setattr(model_route, "ROUTER_MODE", "off")
    monkeypatch.setattr(graph_build, "FOLLOWUPS_ENABLED", False)

    def subagent_llm(tools: list[Any], *, model: str = CHAT_MODEL, **_ignored: Any) -> Any:
        return target.llm(tools, model=None if model == CHAT_MODEL else model)

    monkeypatch.setattr(run_subagent, "make_llm", subagent_llm)


@dataclass(frozen=True)
class Call:
    name: str
    args: dict[str, Any]
    output: str


@dataclass
class Turn:
    question: str
    answer: str
    calls: list[Call]
    asked_approval: list[str] = field(default_factory=list)  # the tools a person was asked about, in order
    approved: bool = True
    prefetched: str = ""

    def called(self, tool: str, /, **args: Any) -> bool:
        """Was `tool` called with these arguments? Positional-only, because a tool argument can be called anything (`use_skill` has `name`)."""
        return any(c.name == tool and all(c.args.get(k) == v for k, v in args.items()) for c in self.calls)

    def ran(self, tool: str) -> list[Call]:
        return [c for c in self.calls if c.name == tool]

    @property
    def retrieved(self) -> list[str]:
        """What this turn read from the knowledge base: the pre-fetched block and every `search_docs` result."""
        return [text for text in (self.prefetched, *(c.output for c in self.ran("search_docs"))) if text]

    def evidence(self) -> str:
        """Everything the model was given and did, as the judge is shown it."""
        lines = [f"Pre-fetched knowledge base text:\n{self.prefetched or '(nothing found)'}"]
        lines += [f"Tool call {c.name}({c.args}) returned:\n{c.output}" for c in self.calls]
        if self.asked_approval:
            lines.append(f"A person was asked to approve {self.asked_approval} and {'approved' if self.approved else 'REJECTED'} it.")
        return "\n\n".join(lines)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content if isinstance(part, dict))


class Conversation:
    """One thread with one domain's agent. The caller binds the world first (`world.bound()`)."""

    def __init__(self, domain: str, target: Any, *, llm_factory: Callable[[list[Any]], Any] | None = None, ctx: dict[str, Any] | None = None) -> None:
        manifest, plugin = DOMAINS[domain]

        async def prefetch(query: str, ctx: Any) -> tuple[str, list[dict[str, Any]]]:
            return await builtin.gather_context(ctx, query)

        deps = graph_build.GraphDeps(model_alias=target.alias, llm_factory=llm_factory or target.llm, search_docs=prefetch)
        self._graph = graph_build.build_graph(manifest, plugin, deps)
        # `ctx`: whose turn it is. A system run's (specs/032) carries the runner's verified roles, which the team-mailbox tools require.
        self._config: Any = {"configurable": {"thread_id": f"eval-{uuid.uuid4()}", "ctx": ctx or CTX}}

    async def say(self, text: str, *, approve: bool = True) -> Turn:
        """One turn. Every approval pause is answered with `approve`."""
        result = await self._graph.ainvoke({"messages": [HumanMessage(content=text)]}, config=self._config)
        asked: list[str] = []
        for _ in range(_MAX_APPROVAL_ROUNDS):
            state = await self._graph.aget_state(self._config)
            if not state.next:
                break
            asked += [c["name"] for c in state.values["messages"][-1].tool_calls]
            result = await self._graph.ainvoke(Command(resume=approve), config=self._config)
        else:
            raise HarnessError(f"still waiting for approval after {_MAX_APPROVAL_ROUNDS} rounds: {asked}")

        messages = current_turn_messages(result["messages"])
        outputs = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}
        calls = []
        for message in messages:
            for call in message.tool_calls if isinstance(message, AIMessage) else ():
                reply = outputs.get(call["id"])
                output = _text(reply.content) if reply is not None else ""
                failed = reply is not None and reply.status == "error" and not output.startswith(_BAD_ARGUMENTS)
                if failed or output == NO_CTX_REFUSAL:
                    raise HarnessError(f"{call['name']} did not run: {output[:300]}")
                calls.append(Call(call["name"], call["args"], output))
        last = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        return Turn(
            question=text,
            answer=_text(last.content) if last is not None else "",
            calls=calls,
            asked_approval=asked,
            approved=approve,
            prefetched=result.get("context") or "",
        )
