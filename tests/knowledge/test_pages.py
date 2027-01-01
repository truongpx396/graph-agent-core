"""Publishing a page and keeping its search copy equal to it (`app/knowledge/pages.py`, specs/039, RETRIEVAL_AND_MODEL_PATTERNS.md 224)."""
import io
import zipfile

from app.agent.tools.builtin import _citation_records
from app.core import metrics
from app.core.security import DEFAULT_POLICY
from app.knowledge import facts_index, pages
from app.knowledge.reading import document_version
from app.ports.outbound.retrieval import document_index
from tests.conftest import metric_value
from tests.knowledge.store_cases import TRAVEL, _travel_page, fact, read, upload

KIM = {"tenant": "acme", "principal": "kim", "claims": {}}


async def _page(knowledge):
    """A travel page with two accepted rules, published in the store and not yet in search."""
    _, hotel, flight, meal = await _travel_page(knowledge, "acme")
    await facts_index.put("acme", [hotel, flight, meal])
    return hotel, flight, meal


def _page_points(search, tenant="acme"):
    return [p for p in search.points.values() if p["tenant"] == tenant and p["kind"] == "document"]


async def test_a_published_page_is_found_like_a_document_with_its_documents_tags_and_opens_from_its_citation(knowledge, search):
    await upload(knowledge, "acme", domains=["support", "sales"])
    _, [hotel] = await read(knowledge, "acme", lambda d: [fact(d, 0)])
    await pages.decide(KIM, hotel.id, "accept")

    version = await pages.publish(KIM, await knowledge.page("acme", hotel.page_id))

    assert version.version == 1 and version.published_by == "kim"
    [point] = _page_points(search)
    assert (point["source"], point["title"], point["domains"]) == (f"page:{hotel.page_id}", "Business travel", ["sales", "support"])
    assert "[From: travel]" in point["text"] and await knowledge.pages_to_index(10) == []
    hits = await document_index.get().search("hotels", scope=DEFAULT_POLICY.lower(KIM, "documents"))
    assert _citation_records(hits)[0]["page_id"] == hotel.page_id


async def test_publishing_again_replaces_the_copy_and_unpublishing_removes_it(knowledge, search):
    hotel, flight, meal = await _page(knowledge)
    await pages.repair_index()
    await pages.decide(KIM, meal.id, "accept", statement="Meals: 60 dollars a day.")

    await pages.publish(KIM, await knowledge.page("acme", hotel.page_id))
    assert "Meals: 60 dollars a day." in "".join(p["text"] for p in _page_points(search)) and len({p["ingest_id"] for p in _page_points(search)}) == 1

    assert await pages.unpublish(KIM, hotel.page_id) and not await pages.unpublish(KIM, hotel.page_id)
    assert _page_points(search) == [] and len(search.points) == 3, "the facts stay for the next document to be compared with"


async def test_an_answer_cached_from_a_page_is_dropped_when_the_page_changes_or_is_taken_down(knowledge, search, told_of_changes):
    """Seen live: a question asked again after a page was republished was answered from before it."""
    hotel, _, _ = await _page(knowledge)
    copies = []
    told_of_changes.seen = lambda: copies.append(len(_page_points(search)))

    await pages.publish(KIM, await knowledge.page("acme", hotel.page_id))
    await pages.unpublish(KIM, hotel.page_id)

    assert told_of_changes.changed == ["acme", "acme"] and copies[0] > 0 and copies[1] == 0, "each time after search has changed"


async def test_a_page_with_nothing_accepted_is_not_published(knowledge, search):
    page = await knowledge.create_page("acme", "p1", "Parking", None, "Where can I park?")
    assert await pages.publish(KIM, page) is None and search.points == {}
    assert await pages.state_fact(KIM, "7a5e0f5c3f3b4a439c390f6f0b7a2d11", "x") is False, "a page that does not exist"


async def test_a_copy_that_could_not_be_written_is_counted_and_written_by_the_next_pass(knowledge, search):
    hotel, *_ = await _page(knowledge)
    before = metric_value(metrics.agent_knowledge_index_failed_total)
    search.fail_upsert = RuntimeError("search is down")
    assert await pages.repair_index() == 1 and metric_value(metrics.agent_knowledge_index_failed_total) == before + 1
    assert (await knowledge.page("acme", hotel.page_id)).published_version == 1, "published all the same"

    search.fail_upsert = None
    assert (await pages.repair_index(), await pages.repair_index()) == (1, 0) and len(_page_points(search)) == 1


async def test_a_new_version_of_a_document_corrects_the_page_and_its_copy_before_anyone_reviews(knowledge, search):
    hotel, flight, meal = await _page(knowledge)
    await pages.repair_index()
    doc, digest = document_version(tenant="acme", source="upload:travel.pdf", title="travel", domains=None, text=TRAVEL.replace("220", "260"), version_id="v2", uploaded_by="ana")

    await pages.register(doc, digest)

    text = "".join(p["text"] for p in _page_points(search))
    assert "220" not in text and "14 days" in text
    assert hotel.id in search.points, "it waits for a decision, so a new fact is still compared with it"


async def test_deleting_a_document_takes_its_facts_off_the_page_out_of_search_and_out_of_the_copy(knowledge, search):
    hotel, *_ = await _page(knowledge)
    await pages.repair_index()

    assert await pages.forget_document("globex", "upload:travel.pdf") == 0 and len(search.points) == 4
    assert await pages.forget_document("acme", "upload:travel.pdf") == 1

    assert search.points == {} and (await knowledge.page("acme", hotel.page_id)).published_version is None


async def test_an_export_holds_the_published_pages_and_links_them(knowledge, search):
    hotel, *_ = await _page(knowledge)
    draft = await knowledge.create_page("acme", "p2", "Parking", None, None)

    with zipfile.ZipFile(io.BytesIO(await pages.export(KIM, [await knowledge.page("acme", hotel.page_id), draft]))) as archive:
        assert sorted(archive.namelist()) == ["business-travel.md", "index.md"]
        assert "[^1]: travel: \"Hotels are capped at 220 dollars a night.\"" in archive.read("business-travel.md").decode()
        assert "- [Business travel](business-travel.md)" in archive.read("index.md").decode()


def test_two_pages_whose_titles_make_one_file_name_do_not_overwrite_each_other():
    taken = {"index.md"}
    assert [pages._file_name(t, taken) for t in ("Travel", "travel!", "Index", "***")] == ["travel.md", "travel-2.md", "index-2.md", "page.md"]
