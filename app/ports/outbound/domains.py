"""Config-first multi-domain composition layer (pattern 23): the ONE StateGraph topology
(`app/agent/graph/build.py`) is adapted to a domain by swapping an `AgentManifest` (config)
plus a `DomainPlugin` (tools/capabilities/policy), never by forking `build_graph()` or
branching on a domain name.

- `AgentManifest` — the YAML/JSON-able part: name, system prompt, which of the plugin's tools
  this deployment exposes.
- `DomainPlugin` — the CODE a manifest can't express: tool implementations, capability
  declarations (read_only/mutating/outward, see `app/agent/tools/builtin.py::SHARED_TOOL_CAPABILITIES`
  and each domain's `tools.py`), and the `Policy` they enforce internally. `build_graph()` never
  calls `.policy()` itself — enforcement lives at the tool-implementation boundary (pattern 17);
  it exists so a plugin can assert/expose its own Policy.

These two types are the agent's plugin port: what the graph asks of a domain, stated so the agent never names a concrete one. The
concrete domains are in `app/domains/<name>/domain.py`; Ecorp is one of them, with no special standing in the graph. See
`tests/agent/test_manifest.py` for a second domain proving the same graph runs with different tools/prompt/Policy.

`DomainCatalog` is the other half: how the runtime gets a domain BY NAME when its caller named none. The adapter is
`app/domains/registry.py`, the one module that names every concrete domain, bound at the composition root.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from app.core.knowledge_scope import KnowledgeScope
from app.core.security import Policy
from app.ports.slot import Slot


@dataclass(frozen=True)
class Effect:
    """What running one call would do, in words, for the person asked to approve it."""

    text: str
    target: str | None = None
    visible_to: str | None = None
    reversible: bool = False  # err toward caution: True only for a call that changes nothing or can be taken back in this app
    # What the call carries that a sentence runs together (a message, a description, a reason), as `(label, value)` rows a card can lay out one under another. `text` stays the
    # whole thing in one line: it is what a channel without a card (Telegram, Slack, the CLI) says, and what a client that predates `fields` shows.
    fields: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ConnectPrompt:
    """A call that could not run until the person connects an account (specs/038 FR-046): a client shows a connect card instead of a plain step."""

    kind: Literal["not_connected", "needs_reconnect"]
    app: str  # the app's id, what the client opens the connect flow for
    app_name: str
    message: str


@dataclass(frozen=True)
class ToolDisplay:
    """How a person is told about a tool (specs/025). Code beside the tool, never model output: the runtime states these facts and every client renders
    them, so none of them shows a tool id, parses arguments or guesses a risk. What a call's arguments or result put into the words is scrubbed and
    bounded where the event is built (`app/agent/graph/tool_display.py`)."""

    label: str  # "Create a support ticket"
    describe: Callable[[Mapping[str, Any]], Effect] | None = None  # the call's arguments -> its effect; for every tool a person approves
    summarize: Callable[[str], str | None] | None = None  # the tool's result -> one line, or None when there is nothing to say
    subject: Callable[[Mapping[str, Any]], str | None] | None = None  # the call's arguments -> what it is about, in a few words, or None
    # Patterns (regular expressions, matched without regard to case) for how an answer says THIS tool did its work, in the past tense: "handed off the lead". An answer that
    # says so while no call of the tool ran is a false report (`output_guardrails.claimed_but_not_run`, specs/037). Only a write whose false report costs something, and
    # only wording that cannot be about someone else's action or a plan.
    claims: tuple[str, ...] = ()
    # The tool's result -> what the person must connect before it can run, or None. Set by connected-app tools only (`app/domains/shared/app_tools.py`).
    connect: Callable[[str], ConnectPrompt | None] | None = None


class DomainPlugin(Protocol):
    """The CODE half of a domain. See this module's docstring for why
    `policy()` exists but is never called by `build_graph()` itself."""

    def tools(self) -> list[Any]:
        """This domain's full tool universe (LangChain `@tool`-decorated
        callables) — `AgentManifest.allowed_tools` picks the subset a
        given deployment actually exposes."""
        ...

    def tool_capabilities(self) -> dict[str, str]:
        """Maps each tool name to `"read_only" | "mutating" | "outward"` —
        see `app/agent/tools/builtin.py::SHARED_TOOL_CAPABILITIES`'s comment for the mandatory
        human_approval gate this feeds (`graph_edge_route_after_agent`, unchanged
        regardless of domain)."""
        ...

    def tool_display(self) -> Mapping[str, ToolDisplay]:
        """Maps each tool name to how a person is told about it. A name missing here gets a generic label and the cautious effect."""
        ...

    def policy(self) -> Policy:
        """This domain's `Policy` — informational (see module docstring):
        the plugin's own `tools()` are expected to already enforce it."""
        ...


@dataclass(frozen=True)
class PlaybookGate:
    """A rule a system run's playbook keeps in code, not in its prompt (specs/037). While a run follows `playbook`, a batch of tool calls that holds one of `tools`
    is refused BEFORE it reaches a person unless `check` returns None; the model is told the reason and tries again. `check` is given what the run has done so far, as
    the arguments of the latest call of each tool that RAN (a call a person declined or a guard refused is not one), and answers in words for the model: what to do first,
    or instead. A gate only removes a call: nothing it allows skips an approval (constitution Principle II)."""

    playbook: str
    tools: frozenset[str]
    check: Callable[[Mapping[str, Mapping[str, Any]]], str | None]


@dataclass(frozen=True)
class AgentManifest:
    """The CONFIG half of a domain. Frozen so a manifest can't be mutated
    out from under a graph already built with it — the same "stamped once,
    read-only from there on" discipline `State["ctx"]` already follows
    (see `app/agent/graph/state.py`'s `State` docstring).
    """

    name: str
    system_prompt: str
    # Subset of the plugin's tool names to actually expose to this
    # deployment's LLM. Empty/omitted means "everything the plugin
    # offers" — a plugin author doesn't have to enumerate every tool name
    # twice just to expose all of them.
    allowed_tools: tuple[str, ...] = ()
    # Whether an answer that cites something is followed by a second model call that suggests follow-up questions (`suggest_followups`, pattern 27).
    # It runs in parallel with the cache write, but `done` waits for both, so it costs a model call and the time of one on every cited answer. A domain
    # whose answers usually end in an action rather than a reading list leaves it off (PRODUCTION_REVIEW.md R30); the node is then not in its graph at all.
    suggest_followups: bool = True
    # Whether `retrieve_context` runs before the model on every turn: a document search and a memory search, each with an embedding, a sparse vector, a
    # Qdrant query and a rerank, for "hi", for "thanks" and for "log an incident" in a domain whose tools do not read documents (PRODUCTION_REVIEW.md R29).
    # With "never" the node is not in the graph and the model sees no pre-fetched documents or memories: a domain that still needs documents must have
    # the `search_docs` tool and its prompt must tell the model to call it. "always" is the shipped behaviour, for every domain: switching one over
    # changes what its answers are grounded on, which `make eval` and the domain's promptfoo suite judge, not a unit test.
    prefetch: Literal["always", "never"] = "always"
    # Whether an answer may be replayed to the same person's near-identical question for an hour (the semantic cache, pattern 22). False for a domain whose
    # answers come from what changes between two questions: a mailbox, a calendar, a page (pattern 212). Neither node then reads or writes the cache.
    cache_answers: bool = True
    # The `mutating` tools that may run without an approval in autonomous mode, once an operator also names them (AUTO_APPROVE_TOOLS). A tool belongs
    # here only if what it writes stays inside the deployment, only adds, is read back only by a call that asks for it (framed as untrusted), and is
    # never treated as instructions later (constitution Principle II). `build_graph` refuses a tool of any other tier (pattern 134).
    auto_approvable: tuple[str, ...] = ()
    # How a person or a platform is told which agent this is (the runtime card, pattern 123). Empty is allowed: the card falls back to the name.
    display_name: str = ""
    description: str = ""
    icon: str = ""
    # Who the domain is built for (docs/ACCESS_PATTERNS.md 172). "staff" is the team's own tools; "public" is an agent a customer talks to, which is held to more:
    # `build_graph` refuses one that lists an `outward` tool or an `auto_approvable` one (a customer's approval must never spend the operator's money or
    # reach outside), and its knowledge scope never includes an untagged document. Open to a person by `app/core/domain_access.py`.
    audience: Literal["staff", "public"] = "staff"
    # The `domains` tags of the documents this domain reads (docs/ACCESS_PATTERNS.md 171). Empty means just its own name. `build_graph` refuses a `search_docs`
    # tool that was bound to another scope than this one.
    knowledge_domains: tuple[str, ...] = ()
    # A domain whose figures are money: every number an answer states must be one a tool returned this turn (or the person's own), or the answer is sent back
    # (`app/agent/graph/number_grounding.py`, pattern 180). The model quotes; a tool computes. Off for every domain that has no such tool.
    numbers_from_tools: bool = False
    # The rules a system run's playbook keeps in code (`PlaybookGate`, specs/037, docs/GRAPH_PATTERNS.md): checked by the batch guard before a call is shown to a person.
    playbook_gates: tuple[PlaybookGate, ...] = ()

    def knowledge_scope(self) -> KnowledgeScope:
        """What this domain may read of the knowledge base: the one value both its `search_docs` tool and its pre-fetch are bound to. A staff domain also reads an untagged
        document (so a document uploaded before tagging existed stays where it was); a public one never does."""
        return KnowledgeScope(domains=self.knowledge_domains or (self.name,), include_untagged=self.audience == "staff")


class DomainCatalog(Protocol):
    def resolve(self, name: str) -> tuple[AgentManifest, DomainPlugin]:
        """The manifest and plugin for `name`. Raises `ValueError`, listing the known names, for an unknown one: a typo'd domain fails loud
        instead of silently falling back to another."""
        ...

    def names(self) -> list[str]:
        """Every domain this process can serve, sorted."""
        ...


domain_catalog: Slot[DomainCatalog] = Slot("domain_catalog", DomainCatalog)
