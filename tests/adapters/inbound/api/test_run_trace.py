"""A system run's start card says which Langfuse trace to look for (specs/034, Part 8, docs/CHANNEL_PATTERNS.md 178).

A run is worked by a queue worker, nobody watches it, and the team opens Langfuse to see what the model was shown. Finding one trace among hundreds by its time was guesswork, so the
card carries the trace the run's first turn was written in, and, when the operator says where a browser reaches Langfuse, a link to it. The id is read from the messages the run
wrote (`ANSWER_TRACE_KEY`), never from the request, and only a whole 32-character hex id is ever passed on."""
import httpx
import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.api.run_card import trace_url
from app.agent.graph.messages import ANSWER_TRACE_KEY
from app.agent.runtime import stream
from app.agent.runtime.transcript import first_trace_id
from app.core.config import settings
from app.core.system_runs import first_message
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX
from tests.fakes.sessions import InMemorySessionStore

TRACE = "23ebba5b149f3f95e9d3183e713d24fe"
LATER = "ffffffffffffffffffffffffffffffff"
THREAD = "sysrun:abc123"
OPENING = first_message("mail-incident-report", "m1a2b3", ("urgent",))


def answer(trace: object, text: str = "", calls: list[dict] | None = None) -> AIMessage:
    return AIMessage(content=text, tool_calls=calls or [], additional_kwargs={ANSWER_TRACE_KEY: trace} if trace is not None else {})


# -- reading the id ---------------------------------------------------------------------------------------------------------------------------------------------


def test_the_first_trace_a_run_was_written_in_is_the_one_found():
    messages = [HumanMessage(content=OPENING), answer(TRACE, calls=[{"name": "read_mail", "args": {}, "id": "c1"}]), ToolMessage(content="ok", tool_call_id="c1"), answer(LATER, "Done")]

    assert first_trace_id(messages) == TRACE


def test_a_message_that_carries_no_trace_is_skipped_and_none_means_the_run_was_not_traced():
    assert first_trace_id([HumanMessage(content=OPENING), answer(None), answer(TRACE)]) == TRACE
    assert first_trace_id([HumanMessage(content=OPENING), answer(None, "Done")]) is None
    assert first_trace_id([]) is None


@pytest.mark.parametrize("odd", ["", "not-hex", TRACE.upper(), TRACE + "0", TRACE[:-1], f"{TRACE}/../x", 12345, ["x"]], ids=repr)
def test_only_a_whole_lowercase_hex_id_is_ever_passed_on(odd):
    assert first_trace_id([answer(odd)]) is None


def test_a_human_message_carrying_the_key_is_not_a_trace_of_the_run():
    assert first_trace_id([HumanMessage(content="hi", additional_kwargs={ANSWER_TRACE_KEY: TRACE})]) is None


# -- the link -----------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "link"),
    [
        ("http://localhost:3000", f"http://localhost:3000/trace/{TRACE}"),
        ("https://langfuse.example.com/", f"https://langfuse.example.com/trace/{TRACE}"),
        ("  https://langfuse.example.com//  ", f"https://langfuse.example.com/trace/{TRACE}"),
        ("", None),
        ("   ", None),
        ("langfuse:3000", None),
        ("javascript:alert(1)", None),
        ("ftp://langfuse", None),
    ],
)
def test_a_link_exists_only_for_an_http_base_the_operator_named(base, link):
    assert trace_url(base, TRACE) == link


# -- the route ----------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def conversation(monkeypatch):
    sessions = InMemorySessionStore()
    sessions.add(THREAD, tenant=TEST_CTX["tenant"], principal=TEST_CTX["principal"], domain="ops")

    class Graph:
        async def aget_state(self, config):
            class State:
                values = {"messages": [HumanMessage(content=OPENING), answer(TRACE, calls=[{"name": "skill_search", "args": {}, "id": "c1"}])]}

            return State()

    async def graph():
        return Graph()

    monkeypatch.setattr(stream.runtime_module, "init_graph_async", graph)
    with session_store.overriding(sessions):
        yield


async def start_card():
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    app.dependency_overrides[deps.get_domain] = lambda: "ops"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        response = await http.get(f"/chat/sessions/{THREAD}/messages")
    assert response.status_code == 200
    return response.json()[0]["start"]


async def test_the_start_card_carries_the_trace_and_a_link_when_the_operator_named_where_langfuse_is(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_public_url", "http://localhost:3000")

    start = await start_card()

    assert start["trace_id"] == TRACE and start["trace_url"] == f"http://localhost:3000/trace/{TRACE}"
    assert start["playbook"] == "mail-incident-report" and start["reference"] == "m1a2b3", "the parts the pipeline chose are untouched"


async def test_without_a_public_url_the_card_has_the_id_and_no_link(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_public_url", "")

    start = await start_card()

    assert start["trace_id"] == TRACE and "trace_url" not in start, "an absent field is left out, as the others are"


async def test_a_run_that_was_not_traced_has_neither(monkeypatch):
    monkeypatch.setattr(settings, "langfuse_public_url", "http://localhost:3000")

    class Untraced:
        async def aget_state(self, config):
            class State:
                values = {"messages": [HumanMessage(content=OPENING), answer(None, calls=[{"name": "skill_search", "args": {}, "id": "c1"}])]}

            return State()

    async def graph():
        return Untraced()

    monkeypatch.setattr(stream.runtime_module, "init_graph_async", graph)

    start = await start_card()

    assert "trace_id" not in start and "trace_url" not in start
