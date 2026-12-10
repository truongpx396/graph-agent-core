"""A document's `domains` tag becomes a Qdrant pre-filter (docs/ACCESS_PATTERNS.md 171).

The filter is the one that keeps a customer-facing domain from reading the team's documents, so each shape is pinned here and the result is proved against a real Qdrant in
tests/integration/test_tenant_isolation_real_qdrant.py. The shape that must never be built is a `should` with nothing in it: Qdrant matches EVERY point for one."""
import pytest
from qdrant_client.models import (
    FieldCondition,
    Filter,
    IsEmptyCondition,
    MatchAny,
    PayloadField,
)

from app.adapters.outbound.qdrant import qdrant_store
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import DEFAULT_POLICY, AccessScope

CTX = {"tenant": "acme", "principal": "ada", "claims": {}}


def _domain_clause(scope: AccessScope) -> Filter:
    nested = [c for c in qdrant_store.scope_filter(scope).must if isinstance(c, Filter)]
    assert len(nested) == 1, "the domain clause is one nested filter, ANDed with the tenant and the kind"
    return nested[0]


def test_a_customer_facing_scope_requires_one_of_its_tags_and_never_matches_an_untagged_point():
    scope = KnowledgeScope(domains=("support-public",), include_untagged=False).narrow(DEFAULT_POLICY.lower(CTX, "documents"))

    clause = _domain_clause(scope)

    assert clause.should == [FieldCondition(key="domains", match=MatchAny(any=["support-public"]))]
    assert not any(isinstance(c, IsEmptyCondition) for c in clause.should)


def test_a_staff_scope_also_reads_a_document_that_lists_no_domain():
    scope = KnowledgeScope(domains=("support", "support-public")).narrow(DEFAULT_POLICY.lower(CTX, "documents"))

    clause = _domain_clause(scope)

    assert clause.should == [
        FieldCondition(key="domains", match=MatchAny(any=["support", "support-public"])),
        IsEmptyCondition(is_empty=PayloadField(key="domains")),
    ]


def test_the_tenant_and_kind_stay_whatever_the_domain_says():
    scope = KnowledgeScope(domains=("support-public",), include_untagged=False).narrow(DEFAULT_POLICY.lower(CTX, "documents"))

    keys = {c.key: c.match.value for c in qdrant_store.scope_filter(scope).must if isinstance(c, FieldCondition)}

    assert keys == {"tenant": "acme", "kind": "document"}


def test_a_scope_with_no_domain_restriction_builds_the_filter_it_always_did():
    built = qdrant_store.scope_filter(DEFAULT_POLICY.lower(CTX, "documents"))

    assert [c.key for c in built.must] == ["tenant", "kind"]


def test_a_memory_filter_has_no_domain_clause():
    built = qdrant_store.scope_filter(DEFAULT_POLICY.lower(CTX, "memories"))

    assert not any(isinstance(c, Filter) for c in built.must)


def test_the_search_filter_carries_the_domain_clause_with_a_topic_and_doc_ids():
    scope = KnowledgeScope(domains=("support-public",), include_untagged=False).narrow(DEFAULT_POLICY.lower(CTX, "documents"))

    built = qdrant_store._build_filter("company", scope, ["id-1"])

    assert any(isinstance(c, Filter) for c in built.must) and any(getattr(c, "key", None) == "topic" for c in built.must)


def test_an_empty_should_is_never_built_even_if_a_scope_slipped_past_its_own_check():
    class Sees_nothing:
        tenant, kind, owner, created_after = "acme", "document", None, None
        domains: tuple[str, ...] = ()
        include_untagged = False

    with pytest.raises(ValueError, match="matches everything"):
        qdrant_store._domain_condition(Sees_nothing())  # type: ignore[arg-type]  # the point: not an AccessScope, which would have refused to exist
