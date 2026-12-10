"""Which documents a domain may read, by the `domains` tag of a document point (docs/ACCESS_PATTERNS.md 171).

The scope only NARROWS what `Policy.lower` gave, and the one dangerous shape, a scope that sees nothing, must be refused instead of becoming an empty filter (which Qdrant reads as
"everything")."""
import pytest

from app.core.knowledge_scope import KnowledgeScope
from app.core.security import DEFAULT_POLICY, AccessScope

CTX = {"tenant": "acme", "principal": "ada", "claims": {}}


def test_a_scope_narrows_the_tenant_scope_and_never_changes_the_tenant():
    wide = DEFAULT_POLICY.lower(CTX, "documents")

    narrow = KnowledgeScope(domains=("support",)).narrow(wide)

    assert (narrow.tenant, narrow.kind, narrow.owner) == ("acme", "document", None)
    assert narrow.domains == ("support",) and narrow.include_untagged is True
    assert wide.domains is None, "the tenant-wide scope is a value, not edited in place"


def test_a_customer_facing_scope_does_not_read_an_untagged_document():
    narrow = KnowledgeScope(domains=("support-public",), include_untagged=False).narrow(DEFAULT_POLICY.lower(CTX, "documents"))

    assert narrow.domains == ("support-public",) and narrow.include_untagged is False


def test_a_memory_is_its_owners_and_is_not_tagged_by_domain():
    memory = DEFAULT_POLICY.lower(CTX, "memories")

    assert KnowledgeScope(domains=("support-public",), include_untagged=False).narrow(memory) == memory


def test_a_scope_that_reads_nothing_is_refused_where_it_is_made():
    with pytest.raises(ValueError, match="reads nothing"):
        KnowledgeScope(domains=(), include_untagged=False)
    with pytest.raises(ValueError, match="sees nothing"):
        AccessScope(tenant="acme", kind="document", domains=(), include_untagged=False)


def test_a_memory_scope_cannot_be_given_domains():
    with pytest.raises(ValueError, match="only a document"):
        AccessScope(tenant="acme", kind="memory", owner="ada", domains=("support",))


@pytest.mark.parametrize("name", ["", " support", "a,b"])
def test_a_domain_tag_is_a_plain_name(name):
    with pytest.raises(ValueError, match="plain name"):
        KnowledgeScope(domains=(name,))
