"""Which finished turns leave a question unanswered, and what is kept of it (RETRIEVAL_AND_MODEL_PATTERNS.md 222). The turns run on a real graph with a scripted model."""
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from app.agent.graph.build import GraphDeps
from app.agent.graph.messages import RETRY_ARTIFACT_KEY
from app.agent.graph.output_guardrails import says_it_does_not_know
from app.agent.runtime import stream as stream_module
from app.agent.runtime import unanswered
from app.agent.runtime.unanswered import why_unanswered
from app.agent.tools.builtin import NOTHING_FOUND
from app.core import metrics
from app.core.config import settings
from app.ports.outbound.domains import AgentManifest, domain_catalog
from app.ports.outbound.sessions import session_store
from tests.agent.fakes import Domain, queue_llm
from tests.conftest import TEST_CTX, metric_value
from tests.ecorp import build_graph
from tests.fakes.sessions import InMemorySessionStore

TENANT, THREAD = TEST_CTX["tenant"], "conv-1"
FULL = "Refunds are paid within 30 days of the return."
GAP = "I couldn't find any information about parental leave in our documents."
READS = frozenset({"search_docs", "check_ticket_status", "skill_search", "use_skill"})


# --- what an answer says when it does not know ---


@pytest.mark.parametrize(
    "answer",
    [
        GAP,
        "I'm sorry, but I don't have specific information about that.",
        "I don\u2019t have any details on the Basic plan.",
        "I was unable to find documentation covering that.",
        "No relevant information was found on this topic.",
        "There is no information about weekend deliveries.",
        "The Pro plan allows refunds for 30 days [1]. The documents do not mention the Basic plan.",
        "Parking is not mentioned in the knowledge base.",
        "I don't know.",
    ],
)
def test_an_answer_that_admits_it_does_not_have_it(answer):
    assert says_it_does_not_know(answer)


@pytest.mark.parametrize(
    "answer",
    [
        FULL,
        "Overtime is not covered by the basic contract [1].",
        "Shipping is not included in the price [2].",
        "There are no documents to sign for a renewal [1].",
        "You do not have to provide any information.",
        "I can't approve that for you, a manager has to.",
        "Do you have any information about the order, such as its number?",
        f"{FULL} It starts on the day we receive it. Keep the receipt. I don't have information about your own order.",
    ],
)
def test_an_answer_that_answers(answer):
    assert not says_it_does_not_know(answer)


# --- why a turn is unanswered ---


def _search(result, status="success", name="search_docs", ident="s1"):
    return [AIMessage(content="", tool_calls=[{"name": name, "args": {"query": "leave"}, "id": ident}]), ToolMessage(content=result, tool_call_id=ident, name=name, status=status)]


def _why(*steps, answer, prefetched=True, **values):
    return why_unanswered({"messages": [HumanMessage("How long is parental leave?"), *steps, AIMessage(answer)], **values}, prefetched=prefetched, reads=READS)


def test_no_document_reached_the_answer():
    assert _why(answer=GAP) == "nothing_found"
    assert _why(*_search(NOTHING_FOUND), answer="Please ask your manager about this one.") == "nothing_found", "whatever the model said, in whatever language"


def test_documents_were_found_without_the_point_asked_for():
    assert _why(answer=GAP, citations=[{"marker": "[1]"}]) == "incomplete"
    assert _why(*_search("<documents>[1] Annual leave ..."), answer=GAP) == "incomplete"


def test_passages_taken_back_because_they_lacked_the_point_were_still_found():
    rejected = AIMessage(GAP, additional_kwargs={RETRY_ARTIFACT_KEY: True})

    assert _why(rejected, answer=GAP, citations=[]) == "incomplete"


def test_a_handover_after_an_empty_search_is_unanswered():
    assert _why(*_search(NOTHING_FOUND), *_search("Ticket 7 escalated", name="escalate_to_human", ident="e1"), answer="I passed this to a colleague.") == "nothing_found"


@pytest.mark.parametrize(
    "turn",
    [
        {"answer": FULL},
        {"answer": FULL, "used_citations": [{"marker": "[1]"}], "steps": _search(NOTHING_FOUND)},
        {"answer": "Ticket 7 is open.", "steps": [*_search(NOTHING_FOUND), *_search("open", name="check_ticket_status", ident="t1")]},
        {"answer": "I couldn't find any information on ticket 9.", "steps": _search("No such ticket", name="check_ticket_status")},
        {"answer": GAP, "prefetched": False},
        {"answer": GAP, "moderation_blocked": True},
    ],
    ids=["answered", "answered from the passages", "answered by another tool", "a tool's own gap", "no document was asked", "refused at the door"],
)
def test_what_is_no_gap_in_the_documents(turn):
    steps = turn.pop("steps", [])
    assert _why(*steps, **turn) is None


# --- a turn, end to end ---


@pytest.fixture(autouse=True)
def named(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "knowledge_editor_roles", "kb-editor")
    monkeypatch.setattr(settings, "unanswered_question_domains", "ecorp")
    with session_store.overriding(InMemorySessionStore()):
        yield


def _graph(monkeypatch, *answers, found=NOTHING_FOUND):
    @tool
    async def search_docs(query: str) -> str:
        """Search."""
        return found

    manifest = AgentManifest(name="ecorp", system_prompt="You answer from documents.", prefetch="never", suggest_followups=False)
    tools = Domain([search_docs], {"search_docs": "read_only"})
    graph = build_graph(GraphDeps(llm=queue_llm(*answers), cache_get=_none), manifest=manifest, domain=tools)

    async def this_graph(*args, **kwargs):
        return graph

    class Catalog:
        def resolve(self, name):
            return manifest, tools

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)
    return domain_catalog.overriding(Catalog())


async def _none(*args, **kwargs):
    return None


SEARCHES = AIMessage(content="", tool_calls=[{"name": "search_docs", "args": {"query": "parental leave length"}, "id": "s1"}])


async def _turn(text="How long is parental leave? I am ana@acme.example", thread=THREAD):
    return [event async for event in stream_module.astream_events_turn(text, thread, TEST_CTX)]


async def test_a_turn_that_found_nothing_keeps_its_question_and_what_was_searched(monkeypatch, unanswered_sink):
    before = metric_value(metrics.agent_unanswered_questions_total, domain="ecorp", reason="nothing_found")
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        events = await _turn()

    [(key, row)] = unanswered_sink.rows.items()
    assert key == (TENANT, THREAD, events[-1]["message_id"])
    assert (row["question"], row["searched_for"], row["reason"]) == ("How long is parental leave? I am [email]", "parental leave length", "nothing_found")
    assert metric_value(metrics.agent_unanswered_questions_total, domain="ecorp", reason="nothing_found") == before + 1


async def test_a_follow_up_that_names_nothing_is_kept_as_what_was_searched(monkeypatch, unanswered_sink):
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        await _turn("And why is that?")

    [row] = unanswered_sink.rows.values()
    assert (row["question"], row["searched_for"]) == ("parental leave length", None)


@pytest.mark.parametrize("setting", ["unanswered_question_domains", "knowledge_editor_roles"])
async def test_nothing_is_kept_unless_the_operator_named_the_domain_and_an_editor(monkeypatch, unanswered_sink, setting):
    monkeypatch.setattr(settings, setting, "")
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        await _turn()

    assert unanswered_sink.rows == {}


async def test_a_system_run_asks_for_nobody(monkeypatch, unanswered_sink):
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        await _turn(thread="sysrun:abc")

    assert unanswered_sink.rows == {}


async def test_a_store_that_cannot_be_reached_costs_the_question_and_not_the_answer(monkeypatch, unanswered_sink, caplog):
    unanswered_sink.fail = ConnectionError("appdata is unreachable")
    before = metric_value(metrics.agent_unanswered_questions_failed_total, op="turn")
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        events = await _turn()

    assert events[-1]["type"] == "done"
    assert metric_value(metrics.agent_unanswered_questions_failed_total, op="turn") == before + 1
    assert "parental" not in json.dumps([record.__dict__ for record in caplog.records if record.name == unanswered.__name__], default=str), "the question is never logged"


# --- a rating ---


async def _rate(rating, unanswered_sink, message_id="a1"):
    conversation = [HumanMessage("hello"), AIMessage("Hi."), HumanMessage("What does the Pro plan cost?"), AIMessage(FULL, id=message_id)]
    await unanswered.note_rating(TEST_CTX, THREAD, "ecorp", message_id, rating, conversation)
    return [(row["question"], row["reason"]) for row in unanswered_sink.rows.values()]


async def test_not_helpful_keeps_the_question_of_that_answer_and_changing_ones_mind_takes_it_back(unanswered_sink):
    assert await _rate("down", unanswered_sink) == [("What does the Pro plan cost?", "not_helpful")]
    assert await _rate("up", unanswered_sink) == []


async def test_a_thumbs_up_does_not_take_back_what_the_turn_itself_found(monkeypatch, unanswered_sink):
    with _graph(monkeypatch, SEARCHES, AIMessage(GAP)):
        message_id = (await _turn())[-1]["message_id"]

    assert len(await _rate("up", unanswered_sink, message_id)) == 1


async def test_a_domain_that_reads_no_documents_keeps_no_rated_question(monkeypatch, unanswered_sink):
    monkeypatch.setattr(settings, "unanswered_question_domains", "assistant")

    await unanswered.note_rating(TEST_CTX, THREAD, "assistant", "a1", "down", [HumanMessage("Summarise my last mail"), AIMessage("...", id="a1")])

    assert unanswered_sink.rows == {}
