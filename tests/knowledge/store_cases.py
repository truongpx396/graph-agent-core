"""What a `KnowledgeStore` must do, as cases both stores are held to: the in-memory fake (test_store_fake.py) and Postgres (tests/integration/test_knowledge_pages_real_postgres.py). A fake that
drifted from the adapter would pass there and mislead every test that uses it. Each case makes its own tenant, so they share one database."""
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from app.core.knowledge_pages import fact_id, page_lines, sentences_of
from app.knowledge.reading import document_version
from app.ports.outbound.knowledge_pages import NewFact

START = datetime(2026, 12, 1, tzinfo=UTC)
TRAVEL = "Hotels are capped at 220 dollars a night. Flights must be booked 14 days ahead. Meals are capped at 60 dollars a day."


def _tenant() -> str:
    return f"t-{uuid.uuid4().hex[:12]}"


async def upload(store, tenant, text=TRAVEL, *, source="upload:travel.pdf", domains=None, at=0):
    doc, digest = document_version(tenant=tenant, source=source, title=source[7:-4], domains=domains, text=text, version_id=uuid.uuid4().hex, uploaded_by="ana")
    done = await store.register_document(replace(doc, queued_at=START + timedelta(minutes=at)), digest=digest)
    return doc, done


def fact(doc, sentence, page="Business travel", statement=None, **more):
    quote = doc.sentences[sentence]
    said = statement or quote
    return NewFact(id=fact_id(doc.tenant, doc.id, sentence, said), statement=said, quote=quote, sentence=sentence, page_title=page, **more)


async def _claim(store, tenant):
    """The shared database may hold other cases' documents: take until this tenant's comes up."""
    for _ in range(50):
        doc = await store.claim_document(lease_seconds=600, max_attempts=3)
        if doc is None or doc.tenant == tenant:
            return doc
    raise AssertionError("this tenant's document never came up")


async def read(store, tenant, make):
    """Claims this tenant's document and finishes it with the facts `make(doc)` gives."""
    doc = await _claim(store, tenant)
    return doc, await store.finish_document(doc, make(doc), dropped=0)


async def published(store, tenant, page_id, expected=None):
    page = await store.page(tenant, page_id)
    return await store.publish(tenant, page_id, title=page.title, lines=page_lines(await store.facts(tenant, page_id=page_id)), by="kim", reason="", expected=expected)


async def _travel_page(store, tenant):
    """A published page with the hotel and flight rules accepted and the meal rule waiting."""
    await upload(store, tenant)
    doc, [hotel, flight, meal] = await read(store, tenant, lambda d: [fact(d, 0), fact(d, 1), fact(d, 2)])
    for f in (hotel, flight):
        await store.decide(tenant, f.id, "accept", by="kim", statement=None, page_id=None, replaces=False)
    assert (await published(store, tenant, hotel.page_id)).version == 1
    return doc, hotel, flight, meal


async def nothing_is_on_a_page_until_a_person_accepts_it(store):
    tenant = _tenant()
    await upload(store, tenant)
    _, facts = await read(store, tenant, lambda d: [fact(d, 0), fact(d, 1)])
    page_id = facts[0].page_id

    assert {f.state for f in facts} == {"waiting"} and {f.page_id for f in facts} == {page_id}, "one topic, one page"
    page = await store.page(tenant, page_id)
    assert (page.accepted, page.waiting, page.published_version) == (0, 2, None)
    assert page_lines(await store.facts(tenant, page_id=page_id)) == []

    await store.decide(tenant, facts[0].id, "accept", by="kim", statement="Hotels: 220 dollars a night at most.", page_id=None, replaces=False)
    page = await store.page(tenant, page_id)
    assert (page.accepted, page.waiting, page.unpublished_changes) == (1, 1, True)
    version = await published(store, tenant, page_id)
    assert [line["statement"] for line in version.lines] == ["Hotels: 220 dollars a night at most."]
    assert version.lines[0]["sources"][0]["quote"] == "Hotels are capped at 220 dollars a night.", "the editor's words, the document's quote"
    assert (await store.page(tenant, page_id)).unpublished_changes is False


async def a_decision_is_made_once_and_can_be_taken_back(store):
    tenant = _tenant()
    await upload(store, tenant)
    _, [f] = await read(store, tenant, lambda d: [fact(d, 0)])

    async def decide(decision):
        return await store.decide(tenant, f.id, decision, by="kim", statement=None, page_id=None, replaces=False)

    assert await decide("reopen") is None, "nothing to take back"
    assert (await decide("reject")).state == "rejected"
    assert await decide("accept") is None, "somebody decided first"
    assert (await decide("reopen")).state == "waiting"
    assert (await decide("accept")).state == "accepted"
    assert await store.decide("another-tenant", f.id, "reopen", by="kim", statement=None, page_id=None, replaces=False) is None


async def a_replacement_keeps_what_was_before_and_undoing_it_restores_exactly_that(store):
    tenant = _tenant()
    await upload(store, tenant)
    _, [old, never_accepted] = await read(store, tenant, lambda d: [fact(d, 0), fact(d, 1)])
    await store.decide(tenant, old.id, "accept", by="kim", statement=None, page_id=None, replaces=False)
    await upload(store, tenant, "From 1 March 2027 hotels are capped at 260 dollars a night. Flights must be booked 21 days ahead.", source="upload:march.pdf")
    _, [new, flight] = await read(store, tenant, lambda d: [
        fact(d, 0, relation="replaces", other_id=old.id, page_id=old.page_id, effective_on=date(2027, 3, 1)), fact(d, 1, relation="conflicts", other_id=never_accepted.id, page_id=old.page_id)
    ])
    for f in (new, flight):
        await store.decide(tenant, f.id, "accept", by="kim", statement=None, page_id=None, replaces=True)

    lines = page_lines(await store.facts(tenant, page_id=old.page_id))
    assert [(line["statement"], line["effective_on"], [b["statement"] for b in line["before"]]) for line in lines] == [
        ("From 1 March 2027 hotels are capped at 260 dollars a night.", "2027-03-01", ["Hotels are capped at 220 dollars a night."]),
        ("Flights must be booked 21 days ahead.", None, ["Flights must be booked 14 days ahead."]),
    ]
    for f in (new, flight):
        await store.decide(tenant, f.id, "reopen", by="kim", statement=None, page_id=None, replaces=False)
    states = {f.id: f.state for f in await store.facts(tenant)}
    assert states[old.id] == "accepted" and states[never_accepted.id] == "waiting", "what nobody had accepted does not come back accepted"


async def a_new_version_moves_what_it_still_says_and_takes_the_rest_off_the_page(store):
    tenant = _tenant()
    _, hotel, flight, meal = await _travel_page(store, tenant)

    doc, done = await upload(store, tenant, "Travel rules\n\nFlights must be booked 14 days ahead. Hotels are capped at 260 dollars a night.", at=5)

    assert done.read_it and done.pages_changed == [hotel.page_id] and done.facts_removed == [meal.id], "an undecided fact of the old text is dropped"
    facts = {f.id: f for f in await store.facts(tenant)}
    assert (facts[flight.id].document_id, facts[flight.id].sentence, facts[flight.id].gone) == (doc.id, 1, False), "the same words: moved, with no model asked"
    assert facts[hotel.id].gone and [f.id for f in await store.facts(tenant, undecided=True)] == [hotel.id]
    version = await store.version(tenant, hotel.page_id)
    assert (version.version, version.published_by, [line["fact_id"] for line in version.lines]) == (2, "system", [flight.id]), "the page stopped saying 220 before anyone reviewed"
    assert (await store.page(tenant, hotel.page_id)).gone == 1

    kept = await store.decide(tenant, hotel.id, "accept", by="kim", statement=None, page_id=None, replaces=False)
    assert (kept.gone, kept.said_by, kept.document_id) == (False, "kim", None), "kept against its document, it is the editor's word"


async def the_same_bytes_again_and_an_older_upload_change_nothing(store):
    tenant = _tenant()
    _, hotel, *_ = await _travel_page(store, tenant)

    for text, at in ((TRAVEL, 9), ("Hotels are free.", -9)):
        _, done = await upload(store, tenant, text, at=at)
        assert (done.read_it, done.pages_changed) == (False, [])
    assert len(await store.documents(tenant, 10)) == 1 and not (await store.facts(tenant, ids=[hotel.id]))[0].gone


async def a_document_that_changes_its_readers_leaves_nothing_on_the_old_page(store):
    tenant = _tenant()
    await upload(store, tenant, domains=["support", "support-public"])
    _, [f] = await read(store, tenant, lambda d: [fact(d, 0)])
    await store.decide(tenant, f.id, "accept", by="kim", statement=None, page_id=None, replaces=False)
    await published(store, tenant, f.page_id)

    _, done = await upload(store, tenant, domains=["support"], at=5)

    assert done.read_it and done.pages_changed == [f.page_id] and done.facts_removed == [f.id]
    assert await store.version(tenant, f.page_id) is None and (await store.page(tenant, f.page_id)).published_version is None, "customers read this page; the document is no longer theirs"


async def deleting_a_document_removes_every_trace_of_it(store):
    tenant = _tenant()
    _, hotel, flight, _ = await _travel_page(store, tenant)
    await upload(store, tenant, "A night in a hotel may cost 220 dollars.", source="upload:guide.pdf")
    _, [again] = await read(store, tenant, lambda d: [fact(d, 0, relation="same", other_id=hotel.id, page_id=hotel.page_id)])
    assert again.state == "repeat"
    assert [s["title"] for s in (await published(store, tenant, hotel.page_id, expected=1)).lines[0]["sources"]] == ["travel", "guide"]

    done = await store.forget_source(tenant, "upload:guide.pdf")
    assert done.facts_removed == [again.id] and done.pages_changed == [hotel.page_id]
    version = await store.version(tenant, hotel.page_id)
    assert [s["title"] for s in version.lines[0]["sources"]] == ["travel"]
    assert "may cost" not in str([v.lines for v in await store.versions(tenant, hotel.page_id, 20)]), "not in an old version either"

    await store.forget_source(tenant, "upload:travel.pdf")
    assert await store.facts(tenant) == [] and await store.documents(tenant, 10) == []
    assert "capped at" not in str(await store.versions(tenant, hotel.page_id, 20)) and (await store.page(tenant, hotel.page_id)).published_version is None


async def what_only_repeated_a_deleted_fact_waits_for_its_own_decision(store):
    tenant = _tenant()
    _, hotel, *_ = await _travel_page(store, tenant)
    await upload(store, tenant, "A night in a hotel may cost 220 dollars.", source="upload:guide.pdf")
    _, [again] = await read(store, tenant, lambda d: [fact(d, 0, relation="same", other_id=hotel.id, page_id=hotel.page_id)])

    await store.forget_source(tenant, "upload:travel.pdf")

    [left] = await store.facts(tenant)
    assert (left.id, left.state, left.relation, left.other_id) == (again.id, "waiting", "new", None)


async def pages_with_other_readers_are_never_mixed(store):
    tenant = _tenant()
    await upload(store, tenant)
    _, [staff] = await read(store, tenant, lambda d: [fact(d, 0)])
    await upload(store, tenant, source="upload:public.pdf", domains=["support-public"])
    _, [customer] = await read(store, tenant, lambda d: [fact(d, 0, page_id=staff.page_id)])

    assert customer.page_id != staff.page_id and customer.domains == ("support-public",), "the page a model or a match named is not enough"
    moved = await store.decide(tenant, staff.id, "accept", by="kim", statement=None, page_id=customer.page_id, replaces=False)
    assert moved is None, "nor may an editor move a team fact onto a customers' page"


async def publishing_is_refused_when_someone_published_meanwhile(store):
    tenant = _tenant()
    _, hotel, *_ = await _travel_page(store, tenant)

    assert await published(store, tenant, hotel.page_id, expected=None) is None
    assert (await published(store, tenant, hotel.page_id, expected=1)).version == 2
    assert await store.unpublish(tenant, hotel.page_id, by="kim") and not await store.unpublish(tenant, hotel.page_id, by="kim")
    assert (await published(store, tenant, hotel.page_id, expected=None)).version == 3, "a number is never used again"
    assert await store.unpublish("another-tenant", hotel.page_id, by="kim") is False


async def a_reader_that_lost_its_claim_stores_nothing(store):
    tenant = _tenant()
    await upload(store, tenant)
    doc = await _claim(store, tenant)
    await upload(store, tenant, "Hotels are capped at 260 dollars a night.", at=5)

    assert await store.finish_document(doc, [fact(doc, 0)], dropped=0) == [], "a newer version arrived while it was read"
    assert await store.facts(tenant) == []
    assert (await _claim(store, tenant)).sentences == ["Hotels are capped at 260 dollars a night."]


async def a_tenants_documents_are_read_one_after_another(store):
    tenant = _tenant()
    await upload(store, tenant)
    await upload(store, tenant, "Hotels are capped at 260 dollars a night.", source="upload:march.pdf", at=1)
    first = await _claim(store, tenant)

    assert await _claim(store, tenant) is None, "the second would not see the facts of the first"
    await store.finish_document(first, [], dropped=0)
    assert (await _claim(store, tenant)).source == "upload:march.pdf"


async def a_page_a_person_starts_is_kept_empty_and_found_by_its_title(store):
    tenant = _tenant()
    page = await store.create_page(tenant, uuid.uuid4().hex, "Parking", None, "Where can I park?")
    assert (await store.create_page(tenant, uuid.uuid4().hex, "parking", None, None)).id == page.id
    assert (await store.create_page(tenant, uuid.uuid4().hex, "Parking", ["support-public"], None)).id != page.id, "other readers, another page"

    said = uuid.uuid4().hex
    assert await store.add_person_fact(tenant, said, page.id, "Staff park behind the building.", "kim", quote=None, state="accepted")
    assert not await store.add_person_fact(tenant, said, page.id, "Staff park behind the building.", "kim", quote=None, state="accepted")
    assert not await store.add_person_fact("another-tenant", uuid.uuid4().hex, page.id, "x", "kim", quote=None, state="accepted")
    page = await store.page(tenant, page.id)
    assert (page.accepted, page.unsourced, page.question) == (1, 1, "Where can I park?")
    assert await store.rename_page(tenant, page.id, "Car park") and not await store.rename_page("another-tenant", page.id, "Mine")


async def pages_are_linked_by_a_shared_document_or_a_contradiction(store):
    tenant = _tenant()
    await upload(store, tenant)
    doc, [hotel, flight, meal] = await read(store, tenant, lambda d: [fact(d, 0), fact(d, 1, page="Flights"), fact(d, 2, page="Meals")])
    await upload(store, tenant, "Hotels are capped at 260 dollars a night.", source="upload:public.pdf", domains=["support-public"])
    _, [other] = await read(store, tenant, lambda d: [fact(d, 0, relation="conflicts", other_id=hotel.id)])
    await store.decide(tenant, meal.id, "reject", by="kim", statement=None, page_id=None, replaces=False)

    links = {frozenset((link.a, link.b)): (link.documents, link.conflicts) for link in await store.links(tenant)}

    assert links == {frozenset((hotel.page_id, flight.page_id)): (("travel",), 0), frozenset((hotel.page_id, other.page_id)): ((), 1)}, "a refused fact links nothing"
    assert await store.links("another-tenant") == []
    assert [d.id for d in await store.documents(tenant, 10, document_id=doc.id)] == [doc.id] and await store.documents("another-tenant", 10, document_id=doc.id) == []


async def the_search_copy_of_a_page_is_known_to_be_behind(store):
    tenant = _tenant()
    _, hotel, *_ = await _travel_page(store, tenant)

    async def behind():
        return [(p.published_version, p.indexed_version) for t, p in await store.pages_to_index(1000) if t == tenant]

    assert await behind() == [(1, None)]
    await store.set_indexed(tenant, hotel.page_id, 1)
    assert await behind() == []
    await store.unpublish(tenant, hotel.page_id, by="kim")
    assert await behind() == [(None, 1)]


async def a_documents_text_is_its_newest_versions_also_under_an_older_id(store):
    tenant, other = _tenant(), _tenant()
    old, _ = await upload(store, tenant, "# Rules\n\nOne is one. Two is two.")
    assert (await store.texts(tenant, [old.id, "nothing"]))[old.id].starts == [0, 1]
    new, _ = await upload(store, tenant, "# Rules\n\nOne is two.", at=1)

    texts = await store.texts(tenant, [old.id, new.id])
    assert {asked: (doc.id, doc.sentences) for asked, doc in texts.items()} == dict.fromkeys((old.id, new.id), (new.id, ["# Rules", "One is two."]))
    assert await store.texts(other, [old.id, new.id]) == {}


async def what_every_published_page_says_is_its_latest_version_and_no_draft(store):
    tenant = _tenant()
    _, hotel, flight, _ = await _travel_page(store, tenant)
    draft = await store.create_page(tenant, uuid.uuid4().hex, "A draft", None, None)
    assert [(v.page_id, v.version, len(v.lines)) for v in await store.published(tenant)] == [(hotel.page_id, 1, 2)]

    await store.decide(tenant, flight.id, "reopen", by="kim", statement=None, page_id=None, replaces=False)
    await published(store, tenant, hotel.page_id, expected=1)
    assert [(v.page_id, v.version, len(v.lines)) for v in await store.published(tenant)] == [(hotel.page_id, 2, 1)]
    was = (await store.page(tenant, hotel.page_id)).title
    await store.rename_page(tenant, hotel.page_id, "Trips")
    now = await store.page(tenant, hotel.page_id)
    assert (now.title, now.published_title, (await store.published(tenant))[0].title) == ("Trips", was, was), "a new title waits for the next publishing"
    await store.unpublish(tenant, hotel.page_id, by="kim")
    assert (await store.page(tenant, hotel.page_id)).published_title is None
    assert await store.published(tenant) == [] and (await store.page(tenant, draft.id)) is not None


CASES = [
    what_every_published_page_says_is_its_latest_version_and_no_draft,
    a_documents_text_is_its_newest_versions_also_under_an_older_id,
    nothing_is_on_a_page_until_a_person_accepts_it,
    a_decision_is_made_once_and_can_be_taken_back,
    a_replacement_keeps_what_was_before_and_undoing_it_restores_exactly_that,
    a_new_version_moves_what_it_still_says_and_takes_the_rest_off_the_page,
    the_same_bytes_again_and_an_older_upload_change_nothing,
    a_document_that_changes_its_readers_leaves_nothing_on_the_old_page,
    deleting_a_document_removes_every_trace_of_it,
    what_only_repeated_a_deleted_fact_waits_for_its_own_decision,
    pages_with_other_readers_are_never_mixed,
    publishing_is_refused_when_someone_published_meanwhile,
    a_reader_that_lost_its_claim_stores_nothing,
    a_tenants_documents_are_read_one_after_another,
    a_page_a_person_starts_is_kept_empty_and_found_by_its_title,
    pages_are_linked_by_a_shared_document_or_a_contradiction,
    the_search_copy_of_a_page_is_known_to_be_behind,
]
assert len(sentences_of(TRAVEL)) == 3
