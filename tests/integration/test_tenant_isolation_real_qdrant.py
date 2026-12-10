"""Principle I's Qdrant half, against a REAL Qdrant: `scope_filter`'s translation of an `AccessScope` into a pre-filter.

`qdrant_store.scope_filter`'s docstring has long said this file "proves the result against a real Qdrant". It did not exist: the translation tenant
isolation rests on was pinned only against a fake (tests/adapters/outbound/qdrant/test_qdrant_store.py), which can drift from the server it imitates
(PRODUCTION_REVIEW.md R09, R21). No model is needed: two tenants and two owners with fixed small vectors, and a query that carries `scope_filter`'s result.

Self-skips (never fails) without Docker, like every `integration` test.
"""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.outbound.qdrant import qdrant_store
from app.core.knowledge_scope import KnowledgeScope
from app.core.security import AccessScope
from tests.containers import ensure_qdrant

pytestmark = pytest.mark.integration

VECTOR = [0.1, 0.2, 0.3]  # every point is equally near the query: only the FILTER decides what comes back
NOW = datetime.now(UTC)


@pytest.fixture
async def collection(monkeypatch):
    info = ensure_qdrant()
    monkeypatch.setattr(qdrant_store, "QDRANT_URL", info["qdrant_url"])
    name = f"isolation-{uuid.uuid4().hex[:10]}"
    await qdrant_store.create_physical(name, 3)
    yield name
    await qdrant_store.get_client().delete_collection(name)


def _point(n: int, **payload):
    return qdrant_store.build_point(str(uuid.uuid5(uuid.NAMESPACE_URL, f"point-{n}")), VECTOR, {"text": f"point {n}", **payload})


async def _seen(collection, scope: AccessScope) -> set[str]:
    response = await qdrant_store.get_client().query_points(
        collection_name=collection, query=VECTOR, using=qdrant_store.DENSE_VECTOR_NAME, query_filter=qdrant_store.scope_filter(scope), limit=50
    )
    return {point.payload["text"] for point in response.points}


@pytest.fixture
async def seeded(collection):
    recent = (NOW - timedelta(days=1)).isoformat()
    points = [
        _point(1, tenant="acme", kind="document"),
        _point(2, tenant="acme", kind="document"),
        _point(3, tenant="globex", kind="document"),
        _point(4, tenant="acme", kind="memory", owner="alice", created_at=recent),
        _point(5, tenant="acme", kind="memory", owner="bob", created_at=recent),
        _point(6, tenant="globex", kind="memory", owner="alice", created_at=recent),
        _point(7, tenant="acme", kind="memory", owner="alice"),  # written before `created_at` existed
        _point(8, tenant="acme", kind="memory", owner="alice", created_at=(NOW - timedelta(days=400)).isoformat()),
    ]
    await qdrant_store.get_client().upsert(collection, points)
    return collection


async def test_a_tenant_sees_only_its_own_documents(seeded):
    assert await _seen(seeded, AccessScope(tenant="acme", kind="document")) == {"point 1", "point 2"}
    assert await _seen(seeded, AccessScope(tenant="globex", kind="document")) == {"point 3"}


async def test_a_tenant_with_nothing_sees_nothing_and_never_another_tenants_points(seeded):
    assert await _seen(seeded, AccessScope(tenant="initech", kind="document")) == set()


async def test_a_document_scope_never_returns_a_memory_and_a_memory_scope_never_a_document(seeded):
    assert {"point 4", "point 5"}.isdisjoint(await _seen(seeded, AccessScope(tenant="acme", kind="document")))
    assert {"point 1", "point 2"}.isdisjoint(await _seen(seeded, AccessScope(tenant="acme", kind="memory", owner="alice")))


async def test_a_memory_scope_sees_only_its_owners_memories_in_its_own_tenant(seeded):
    cutoff = NOW - timedelta(days=365)

    assert await _seen(seeded, AccessScope(tenant="acme", kind="memory", owner="alice", created_after=cutoff)) == {"point 4"}
    assert await _seen(seeded, AccessScope(tenant="acme", kind="memory", owner="bob", created_after=cutoff)) == {"point 5"}
    assert await _seen(seeded, AccessScope(tenant="globex", kind="memory", owner="alice", created_after=cutoff)) == {"point 6"}


async def test_a_point_with_no_created_at_is_excluded_by_a_retention_cutoff_and_so_is_an_old_one(seeded):
    """Qdrant never satisfies a range condition with a missing field: a memory written before the field existed is invisible, not visible for ever."""
    cutoff = NOW - timedelta(days=365)

    without_cutoff = await _seen(seeded, AccessScope(tenant="acme", kind="memory", owner="alice"))
    with_cutoff = await _seen(seeded, AccessScope(tenant="acme", kind="memory", owner="alice", created_after=cutoff))

    assert {"point 4", "point 7", "point 8"} <= without_cutoff, "control: with no cutoff they are all there"
    assert with_cutoff == {"point 4"}


async def test_the_collection_carries_the_payload_indexes_the_filters_use(collection):
    info = await qdrant_store.get_client().get_collection(collection)

    assert {"tenant", "kind", "owner", "topic", "source", "domains", "created_at"} <= set(info.payload_schema)
    assert info.payload_schema["tenant"].params.is_tenant is True
    assert str(info.payload_schema["created_at"].data_type.value) == "datetime"


async def test_the_index_function_is_safe_to_run_again_on_a_live_collection(collection):
    await qdrant_store.ensure_payload_indexes(collection)
    await qdrant_store.ensure_payload_indexes(collection)

    assert "tenant" in (await qdrant_store.get_client().get_collection(collection)).payload_schema


@pytest.fixture
async def tagged(collection):
    """One tenant's documents, tagged and not, plus a memory and another tenant's customer-facing page: the cases a domain scope must tell apart."""
    points = [
        _point(21, tenant="acme", kind="document", domains=["support-public"]),
        _point(22, tenant="acme", kind="document", domains=["support"]),
        _point(23, tenant="acme", kind="document", domains=["support", "support-public"]),
        _point(24, tenant="acme", kind="document"),  # untagged: uploaded before tags existed
        _point(25, tenant="acme", kind="document", domains=[]),  # an empty list is untagged too
        _point(26, tenant="acme", kind="document", domains=["ops"]),
        _point(27, tenant="globex", kind="document", domains=["support-public"]),
        _point(28, tenant="acme", kind="memory", owner="alice", created_at=(NOW - timedelta(days=1)).isoformat()),
    ]
    await qdrant_store.get_client().upsert(collection, points)
    return collection


def _narrow(domains, *, untagged):
    return KnowledgeScope(domains=domains, include_untagged=untagged).narrow(AccessScope(tenant="acme", kind="document"))


async def test_a_customer_facing_scope_sees_only_what_was_tagged_for_it_in_its_own_tenant(tagged):
    """The reason for the tag: an untagged page, the team's page and another tenant's customer page are all invisible to a customer."""
    assert await _seen(tagged, _narrow(("support-public",), untagged=False)) == {"point 21", "point 23"}


async def test_a_staff_scope_sees_its_own_tag_and_every_untagged_document(tagged):
    """No backfill: a document uploaded before tags existed is still where it was, in an empty list as in a missing key."""
    assert await _seen(tagged, _narrow(("support",), untagged=True)) == {"point 22", "point 23", "point 24", "point 25"}


async def test_the_support_team_that_also_reads_the_customer_pages_sees_both(tagged):
    assert await _seen(tagged, _narrow(("support", "support-public"), untagged=True)) == {"point 21", "point 22", "point 23", "point 24", "point 25"}


async def test_a_domain_never_sees_another_teams_tagged_page(tagged):
    assert "point 26" not in await _seen(tagged, _narrow(("support", "support-public"), untagged=True))
    assert "point 22" not in await _seen(tagged, _narrow(("ops",), untagged=True))


async def test_a_scope_with_no_domain_restriction_still_sees_the_whole_tenant(tagged):
    assert await _seen(tagged, AccessScope(tenant="acme", kind="document")) == {f"point {n}" for n in (21, 22, 23, 24, 25, 26)}


async def test_a_memory_scope_is_not_touched_by_the_domain_tag(tagged):
    cutoff = NOW - timedelta(days=365)

    assert await _seen(tagged, AccessScope(tenant="acme", kind="memory", owner="alice", created_after=cutoff)) == {"point 28"}
