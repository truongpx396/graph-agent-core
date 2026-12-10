"""What a domain built for customers may not be (docs/ACCESS_PATTERNS.md 172, constitution 6.0.0 Principle II).

Mandatory approval asks the conversation's owner, which in a customer-facing domain is the customer. These are the three things a customer's approval must never be able to
do, each refused when the graph is BUILT so the mistake is a failed start and not a reviewer's catch."""
import pytest
from langchain_core.tools import tool

from app.agent.graph.audience import check_audience
from app.agent.graph.build import GraphDeps, build_graph
from app.agent.tools.builtin import make_search_docs, search_docs
from app.core.knowledge_scope import KnowledgeScope
from app.domains.registry import DOMAINS
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, queue_llm

SCOPE = KnowledgeScope(domains=("help",), include_untagged=False)


@tool
async def open_it(text: str) -> str:
    """Open a thing of the caller's own."""
    return "opened"


@tool
async def post_it(text: str) -> str:
    """Post to the team's channel."""
    return "posted"


@tool
async def look_it_up(text: str) -> str:
    """Look something up."""
    return "found"


CAPABILITIES = {"open_it": "mutating", "post_it": "outward", "look_it_up": "read_only", "search_docs": "read_only"}


def manifest(**kw) -> AgentManifest:
    return AgentManifest(name="help", system_prompt="You help customers.", audience="public", knowledge_domains=("help",), prefetch="never", suggest_followups=False, **kw)


def tools(*extra):
    return [open_it, look_it_up, make_search_docs(SCOPE), *extra]


def test_a_customer_facing_domain_of_own_scope_writes_and_reads_is_built():
    check_audience(manifest(), tools(), CAPABILITIES)


def test_an_outward_tool_is_refused():
    with pytest.raises(ValueError, match="outward tools: post_it"):
        check_audience(manifest(), tools(post_it), CAPABILITIES)


def test_a_tool_with_no_capability_entry_counts_as_outward():
    with pytest.raises(ValueError, match="outward tools: post_it"):
        check_audience(manifest(), tools(post_it), {k: v for k, v in CAPABILITIES.items() if k != "post_it"})


def test_autonomous_mode_is_refused_for_a_customer():
    with pytest.raises(ValueError, match="auto_approvable tools: open_it"):
        check_audience(manifest(auto_approvable=("open_it",)), tools(), CAPABILITIES)


@pytest.mark.parametrize("unbound", [search_docs, make_search_docs(KnowledgeScope(domains=("help", "ops"), include_untagged=False)), make_search_docs(KnowledgeScope(domains=("help",)))])
def test_a_search_that_is_not_bound_to_the_domains_own_scope_is_refused(unbound):
    with pytest.raises(ValueError, match="not bound to its own knowledge scope"):
        check_audience(manifest(), [open_it, unbound], CAPABILITIES)


def test_a_staff_domain_is_not_held_to_these_rules():
    check_audience(AgentManifest(name="team", system_prompt="x"), tools(post_it), CAPABILITIES)


def test_every_problem_is_listed_at_once():
    with pytest.raises(ValueError) as found:
        check_audience(manifest(auto_approvable=("open_it",)), [open_it, post_it, search_docs], CAPABILITIES)

    assert all(part in str(found.value) for part in ("outward tools", "auto_approvable tools", "not bound"))


def test_the_graph_is_not_built_for_a_customer_facing_domain_with_an_outward_tool():
    with pytest.raises(ValueError, match="built for customers"):
        build_graph(manifest(), Domain(tools(post_it), CAPABILITIES), GraphDeps(llm=queue_llm()))


def test_the_graph_is_built_for_a_clean_one():
    assert build_graph(manifest(), Domain(tools(), CAPABILITIES), GraphDeps(llm=queue_llm())) is not None


def test_a_public_scope_never_reads_an_untagged_document():
    assert manifest().knowledge_scope() == SCOPE
    assert AgentManifest(name="team", system_prompt="x").knowledge_scope() == KnowledgeScope(domains=("team",), include_untagged=True)


def test_every_customer_facing_domain_in_the_registry_passes_its_own_rules():
    """The shipped one is `support-public`; a second customer-facing domain added tomorrow is held to the same."""
    public = {name: pair for name, pair in DOMAINS.items() if pair[0].audience == "public"}

    assert "support-public" in public
    for manifest_, plugin in public.values():
        check_audience(manifest_, plugin.tools(), plugin.tool_capabilities())
