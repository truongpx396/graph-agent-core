"""What each domain's retrieval reads is its manifest's `knowledge_scope()` (docs/ACCESS_PATTERNS.md 171).

A domain reads documents two ways, the `search_docs` tool the model calls and the pre-fetch `build_graph` runs before every turn. Both are bound to ONE value, the manifest's, and a
test holds them to it for every domain in the registry: a domain added tomorrow, or a tool rebuilt without its scope, fails here and not in a customer's answer. The assertions
are made on the scope the store is handed, the last place anything can be checked before Qdrant."""
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from app.agent.graph import build as graph_build
from app.agent.graph.build import GraphDeps, build_graph
from app.agent.tools import run_subagent
from app.agent.tools.builtin import KNOWLEDGE_SCOPE_KEY
from app.agent.tools.subagent_catalog import SubagentRecord
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import AccessScope
from app.domains.registry import DOMAINS
from app.ports.outbound.retrieval import SearchHit, document_index
from tests.agent.fakes import queue_llm, scripted_llm

REAL_DEFAULT_SEARCH = graph_build.default_search  # before the autouse stand-in replaces it for the test
CTX = {"tenant": "acme", "principal": "cust-1", "claims": {}}


class RecordingIndex:
    def __init__(self):
        self.scopes: list[AccessScope] = []

    async def search(self, query, *, scope, **kwargs):
        self.scopes.append(scope)
        return [SearchHit("doc-1", 0.9, {"text": "a page", "title": "t", "parent_text": "a page", "kind": scope.kind})]


@pytest.fixture
def index():
    recording = RecordingIndex()
    with document_index.overriding(recording):  # type: ignore[arg-type]  # a recorder, not an adapter
        yield recording


def _search_tools(plugin):
    return [t for t in plugin.tools() if t.name == "search_docs"]


@pytest.mark.parametrize("domain", sorted(DOMAINS))
def test_a_domains_search_tool_is_bound_to_its_manifests_scope(domain):
    manifest, plugin = DOMAINS[domain]

    for tool in _search_tools(plugin):
        assert (tool.metadata or {}).get(KNOWLEDGE_SCOPE_KEY) == manifest.knowledge_scope(), f"{domain}: search_docs reads something other than the manifest says"


def test_every_domain_that_reads_documents_has_a_bound_search_or_none():
    assert {d for d, (_, p) in DOMAINS.items() if _search_tools(p)} == {"ecorp", "finance", "support", "sales", "support-public"}


def test_the_customer_facing_domain_reads_only_what_was_published_for_it():
    manifest, _ = DOMAINS["support-public"]

    assert manifest.knowledge_scope() == KnowledgeScope(domains=("support-public",), include_untagged=False)


def test_the_support_team_also_reads_the_customer_pages_unless_the_operator_turns_it_off():
    assert DOMAINS["support"][0].knowledge_scope() == KnowledgeScope(domains=("support", "support-public"), include_untagged=True)


@pytest.mark.parametrize("domain", sorted(d for d in DOMAINS if _search_tools(DOMAINS[d][1])))
async def test_the_search_tool_hands_the_store_the_domains_scope_and_the_callers_tenant(domain, index):
    manifest, plugin = DOMAINS[domain]
    tool = _search_tools(plugin)[0]

    await tool.ainvoke({"query": "refund policy", "topic": None, "doc_ids": None}, config={"configurable": {"ctx": CTX}})

    scope = index.scopes[-1]
    expected = manifest.knowledge_scope()
    assert (scope.tenant, scope.kind, scope.domains, scope.include_untagged) == ("acme", "document", expected.domains, expected.include_untagged)


@pytest.mark.parametrize("domain", sorted(DOMAINS))
async def test_the_prefetch_reads_the_same_documents_as_the_tool(domain, index, monkeypatch):
    """`build_graph` binds the manifest's scope into the pre-fetch; the recorded call is what the retrieval node makes before the model's first token."""
    manifest, plugin = DOMAINS[domain]
    seen = {}

    def spy(search):
        seen["search"] = search
        return lambda state, config=None: {}

    monkeypatch.setattr(graph_build, "default_search", REAL_DEFAULT_SEARCH)
    monkeypatch.setattr(graph_build, "make_graph_node_retrieve_context", spy)

    build_graph(manifest, plugin, GraphDeps(llm=queue_llm(AIMessage(content="ok"))))

    await seen["search"]("how do refunds work", CTX)
    documents = [s for s in index.scopes if s.kind == "document"]
    memories = [s for s in index.scopes if s.kind == "memory"]
    expected = manifest.knowledge_scope()
    assert [(s.domains, s.include_untagged) for s in documents] == [(expected.domains, expected.include_untagged)]
    assert [s.domains for s in memories] == [None], "a memory is its owner's: the domain tag does not touch it"


async def test_a_specialist_reads_what_the_domain_that_delegated_to_it_reads(monkeypatch):
    """The nested graph pre-fetches too. Built from `record.name` alone it would read `(<specialist>,)` and lose the parent's pages, or, under a public parent, read untagged ones."""
    asked: list[KnowledgeScope | None] = []

    async def search(query, ctx, knowledge=None):
        asked.append(knowledge)
        return "", []

    monkeypatch.setattr(graph_build, "default_search", search)
    record = SubagentRecord("researcher", "d", "You research.", (), None, ("support",), Path("x"))

    async def delegate(scope):
        await run_subagent.run_subagent_impl(
            "researcher", "look", {"configurable": {"ctx": CTX}}, domain="support",
            registry={"researcher": (record, ())}, tools_by_name={}, llm=scripted_llm(lambda _m: AIMessage(content="done")), knowledge=scope,
        )

    await delegate(KnowledgeScope(domains=("support", "support-public")))
    await delegate(KnowledgeScope(domains=("support-public",), include_untagged=False))
    await delegate(None)

    assert asked == [
        KnowledgeScope(domains=("support", "support-public")),
        KnowledgeScope(domains=("support-public",), include_untagged=False),
        KnowledgeScope(domains=("support",)),
    ]
