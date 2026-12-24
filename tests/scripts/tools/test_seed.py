"""`make ingest` (scripts/tools/seed.py) clears the pages a customer may see for the customer-facing domain, and takes none from a staff domain (docs/ACCESS_PATTERNS.md 171).

Before this the seed tagged nothing, so a fresh stack's `support-public` agent had no document it could read: an untagged page is the team's, and a customer-facing domain never
reads one. The tags are data in `scripts/tools/sample_docs.py`; what is held here is that the seed hands them to the ingest pipeline, that they name real domains, and that tagging
a page for customers never hides it from a staff domain that read it before."""
import pytest

from app.core.knowledge_scope import KnowledgeScope
from app.domains.registry import DOMAINS
from scripts.tools import seed
from scripts.tools.sample_docs import DOCS, SampleDoc

CUSTOMER_PAGES = {"Ecorp: About", "Ecorp: Support Hours"}


def _staff_domains_that_search_documents() -> list[str]:
    return sorted(
        name for name, (manifest, plugin) in DOMAINS.items() if manifest.audience == "staff" and any(tool.name == "search_docs" for tool in plugin.tools())
    )


def _reads(doc: SampleDoc, scope: KnowledgeScope) -> bool:
    tags = set(doc.get("domains", []))
    return bool(tags & set(scope.domains)) if tags else scope.include_untagged


@pytest.fixture
def ingested(monkeypatch):
    calls: list[dict] = []

    async def fake_ingest_text(text, **kwargs):
        calls.append(kwargs)
        return 1

    async def fake_ensure_collection(dim):
        return None

    async def fake_dim():
        return 8

    monkeypatch.setattr(seed, "wire", lambda: None)
    monkeypatch.setattr(seed.qdrant_store, "ensure_collection", fake_ensure_collection)
    monkeypatch.setattr(seed, "embedding_dim", fake_dim)
    monkeypatch.setattr(seed.ingestor, "ingest_text", fake_ingest_text)
    return calls


async def test_the_seed_hands_each_documents_tags_to_the_ingest_pipeline(ingested):
    await seed.main()

    assert {call["title"]: call["domains"] for call in ingested} == {doc["title"]: doc.get("domains") for doc in DOCS}


def test_the_pages_a_customer_may_see_are_the_two_company_notes_and_nothing_else_is_cleared():
    assert {doc["title"] for doc in DOCS if "support-public" in doc.get("domains", [])} == CUSTOMER_PAGES


def test_every_tag_in_the_seed_names_a_domain_that_exists():
    unknown = {tag for doc in DOCS for tag in doc.get("domains", [])} - set(DOMAINS)

    assert not unknown, f"a typo here hides a page from the domain it was meant for: {unknown}"


def test_the_staff_domains_that_search_documents_are_the_four_the_seed_tags_for():
    assert _staff_domains_that_search_documents() == ["ecorp", "finance", "sales", "support"]


@pytest.mark.parametrize("domain", _staff_domains_that_search_documents())
def test_tagging_a_page_for_customers_hides_none_of_the_seed_from_a_staff_domain(domain):
    scope = DOMAINS[domain][0].knowledge_scope()

    # The pages tagged for customers: tagging one must not take it from a staff domain that read it. (A page tagged for one staff domain only, as finance's own are, is that domain's.)
    assert [doc["title"] for doc in DOCS if "support-public" in doc.get("domains", []) and not _reads(doc, scope)] == []


def test_the_customer_facing_domain_reads_the_company_notes_and_none_of_the_teams_reading():
    scope = DOMAINS["support-public"][0].knowledge_scope()

    assert {doc["title"] for doc in DOCS if _reads(doc, scope)} == CUSTOMER_PAGES


def test_the_finance_pages_are_read_by_the_finance_domain_and_by_no_other_domain():
    finance = {doc["title"] for doc in DOCS if doc.get("domains") == ["finance"]}

    assert len(finance) == 4
    assert {doc["title"] for doc in DOCS if _reads(doc, DOMAINS["finance"][0].knowledge_scope())} >= finance
    for name in ("ecorp", "sales", "support", "support-public"):
        assert not finance & {doc["title"] for doc in DOCS if _reads(doc, DOMAINS[name][0].knowledge_scope())}, f"{name} must not read the finance pages"
