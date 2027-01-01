"""Facts out of a conversation (`app/knowledge/drafts.py`, specs/039 US8, RETRIEVAL_AND_MODEL_PATTERNS.md 225): only what a person wrote, and nothing kept until an editor picks it."""
import pytest

from app.knowledge import drafts
from app.knowledge.drafts import Chosen
from tests.knowledge.store_cases import fact, read, upload

CTX = {"tenant": "acme", "principal": "kim", "claims": {"roles": ["kb-editor"]}}
SAID = "We agreed: hotels are capped at 260 dollars a night."
RULE = "Hotels are capped at 260 dollars a night."
TALK = [
    {"index": 0, "role": "user", "text": "What is the hotel limit?", "author": "Ana"},
    {"index": 1, "role": "assistant", "text": "Hotels are capped at 999 dollars a night."},
    {"index": 2, "role": "user", "text": SAID, "author": "Bo"},
]


@pytest.fixture
def talk(monkeypatch):
    messages = [dict(m) for m in TALK]

    async def transcript(thread_id):
        return messages

    monkeypatch.setattr(drafts, "get_session_messages", transcript)
    return messages


def _found(sentence=2, statement=RULE):
    return {"facts": [{"statement": statement, "sentences": [sentence], "page": "Business travel"}]}


async def test_a_draft_is_what_a_person_wrote_and_is_not_kept(knowledge, search, model, talk):
    model.script[:] = [_found()]

    [draft] = await drafts.propose(CTX, "t1", "support", own=False)

    assert (draft.fact.statement, draft.fact.quote, draft.said_by, draft.other) == (RULE, SAID, "Bo", None)
    assert "999" not in model.asked[0].human and "What is the hotel limit?" in model.asked[0].human, "the assistant's answer is never shown to the model"
    assert model.asked[0].llm.tools == [] and model.asked[0].ctx["principal"] == "kim", "metered on the editor who asked"
    assert await knowledge.facts("acme") == [] and await knowledge.pages("acme") == [] and search.points == {}


async def test_a_draft_that_changes_a_known_rule_is_kept_beside_it(knowledge, search, model, talk):
    await upload(knowledge, "acme", domains=["support"])
    _, [hotel] = await read(knowledge, "acme", lambda d: [fact(d, 0)])
    await drafts.facts_index.put("acme", [hotel])
    model.script[:] = [_found(), {"answers": {"1": {"known": 1, "is": "replaces"}}}]

    [draft] = await drafts.propose(CTX, "t1", "support", own=False)
    assert (draft.fact.relation, draft.other.id) == ("conflicts", hotel.id), "nobody said from when, so it is for a person to say which holds"
    chosen = Chosen(RULE, draft.fact.quote, "Business travel", relation="conflicts", other_id=hotel.id)

    assert await drafts.keep(CTX, "t1", "support", [chosen], own=False) == 1
    [kept] = [f for f in await knowledge.facts("acme") if f.id != hotel.id]
    assert (kept.state, kept.said_by, kept.quote, kept.page_id, kept.relation, kept.other_id) == ("waiting", "Bo", SAID, hotel.page_id, "conflicts", hotel.id), "it waits, named after who wrote it"
    assert await drafts.keep(CTX, "t1", "support", [chosen], own=False) == 0, "asked twice, kept once"


@pytest.mark.parametrize("chosen", [
    Chosen("Hotels are capped at 999 dollars a night.", "Hotels are capped at 999 dollars a night.", "Business travel"),  # the assistant said it
    Chosen("Hotels are capped at 400 dollars a night.", SAID, "Business travel"),  # a number nobody wrote
    Chosen(RULE, "What is the hotel limit? " + SAID, "Business travel"),  # two people's words as one quote
    Chosen(RULE, " ", "Business travel"),
    Chosen(RULE, SAID, " "),
])
async def test_what_nobody_in_the_conversation_wrote_is_not_kept(knowledge, search, talk, chosen):
    assert await drafts.keep(CTX, "t1", "support", [chosen], own=False) == 0
    assert await knowledge.facts("acme") == [] and await knowledge.pages("acme") == [], "and no empty page is left"


async def test_a_fact_other_people_read_is_not_put_beside_a_draft(knowledge, search, talk):
    await upload(knowledge, "acme", domains=["support-public"])
    _, [theirs] = await read(knowledge, "acme", lambda d: [fact(d, 0)])

    assert await drafts.keep(CTX, "t1", "support", [Chosen(RULE, SAID, "Business travel", relation="replaces", other_id=theirs.id)], own=False) == 1
    [kept] = [f for f in await knowledge.facts("acme") if f.id != theirs.id]
    assert (kept.relation, kept.other_id, kept.domains) == ("new", None, ("support",)) and kept.page_id != theirs.page_id


async def test_an_unsigned_message_is_the_owners_and_nobody_elses(knowledge, search, model, talk):
    talk[:] = [{"index": 0, "role": "user", "text": SAID}]
    assert await drafts.propose(CTX, "t1", "support", own=False) == [] and model.asked == [], "nobody can be named, so no model is asked"

    model.script[:] = [_found(1)]
    [draft] = await drafts.propose(CTX, "t1", "support", own=True)
    assert draft.said_by == "kim"


async def test_what_started_a_system_run_is_not_a_colleagues_word(knowledge, search, model, talk):
    talk[:] = [{"index": 0, "role": "user", "text": SAID, "author": "mail-watcher"}]
    assert await drafts.propose(CTX, "sysrun:1", "support", own=False) == [] and model.asked == []
