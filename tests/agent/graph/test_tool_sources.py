"""What `search_docs` finds is a source of the turn: numbered after the pre-fetched ones and kept in the answer (GRAPH_PATTERNS.md pattern 129).

Found live: a "who is <name>?" turn pre-fetched five passages of a book, the model then searched, and the search numbered its results from [1] again.
The answer cited [2] and [3] of the SEARCH; `check_output` compared them with the pre-fetched [2] and [3], removed both and sent no sources at all.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.types import Command

from app.adapters.outbound.qdrant import qdrant_store
from app.agent.graph.build import GraphDeps
from app.agent.graph.tool_sources import number_tool_sources
from app.agent.runtime import stream as stream_module
from app.agent.tools.builtin import ToolSources, search_docs
from app.core.untrusted import OPEN_TAG
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, cfg, queue_llm
from tests.ecorp import build_graph

BOOK = "Agent status bars embed structured meta information so a model can track its task progress."
PERSON = "Priya Nair is a staff engineer who leads the platform team and reviews its designs."
HOURS = "Support hours are nine to five on weekdays, and support is free for open source users."
PREFETCHED = [{"marker": "[1]", "doc_id": "b1", "title": "Book", "text": BOOK, "score": -0.1}]
ANSWER = "Priya Nair is a staff engineer who leads the platform team [2]."


class _Point:
    def __init__(self, point_id, title, text):
        self.id, self.score, self.payload = point_id, 1.0, {"title": title, "text": text}


@pytest.fixture
def index(monkeypatch):
    """What the document index returns for a query; anything not listed finds nothing."""
    found = {"Priya": [_Point("c1", "Team", PERSON)], "hours": [_Point("h1", "Hours", HOURS)], "book": [_Point("b1", "Book", BOOK)]}

    async def hybrid_search(query_text, **_kwargs):
        return found.get(query_text, [])

    monkeypatch.setattr(qdrant_store, "hybrid_search", hybrid_search)


async def _prefetch(query, ctx=None):
    return f"[1] {BOOK}", list(PREFETCHED)


def _graph(*replies, seen=None, prefetch="always"):
    domain = Domain([search_docs], {"search_docs": "read_only"})
    manifest = AgentManifest(name="shelf", system_prompt="You look things up.", prefetch=prefetch, suggest_followups=False)
    return build_graph(GraphDeps(llm=queue_llm(*replies, seen=seen), search_docs=_prefetch), manifest=manifest, domain=domain)


def _search(*queries):
    return AIMessage(content="", tool_calls=[{"name": "search_docs", "args": {"query": q, "topic": None, "doc_ids": None}, "id": f"call-{q}"} for q in queries])


async def _run(graph, question="who is Priya ?"):
    result = await graph.ainvoke({"messages": [HumanMessage(content=question)]}, cfg())
    return result, [m for m in result["messages"] if isinstance(m, ToolMessage)]


async def test_a_marker_for_a_searched_passage_stays_in_the_answer_and_reaches_the_client(index):
    graph = _graph(call("search_docs", {"query": "Priya", "topic": None, "doc_ids": None}, "c1"), AIMessage(content=ANSWER))
    run = stream_module._run_graph_stream(graph, {"messages": [HumanMessage(content="who is Priya ?")]}, cfg(), trace=None)
    events = [event async for event in run]

    sources = next(event["items"] for event in events if event["type"] == "citations")
    assert [(c["marker"], c["title"], c["text"]) for c in sources] == [("[2]", "Team", PERSON)]
    assert "retry" not in [event["type"] for event in events]  # nothing was rewritten: the answer is shown as the model wrote it


async def test_the_model_reads_the_searched_passage_under_the_number_it_is_recorded_as(index):
    seen: list = []
    result, tool_messages = await _run(_graph(call("search_docs", {"query": "Priya"}, "c1"), AIMessage(content=ANSWER), seen=seen))

    assert tool_messages[0].content.startswith(f"{OPEN_TAG}\n[2] {PERSON}")
    assert tool_messages[0].artifact is None  # not stored twice in the checkpoint
    assert [m.content for m in seen[-1] if isinstance(m, ToolMessage)] == [tool_messages[0].content]
    assert [c["marker"] for c in result["citations"]] == ["[1]", "[2]"]
    assert result["messages"][-1].content == ANSWER


async def test_two_searches_at_once_never_share_a_number(index):
    result, tool_messages = await _run(_graph(_search("Priya", "hours"), AIMessage(content=ANSWER)))

    assert [(c["marker"], c["title"]) for c in result["citations"]] == [("[1]", "Book"), ("[2]", "Team"), ("[3]", "Hours")]
    assert [m.content.split("\n")[1][:3] for m in tool_messages] == ["[2]", "[3]"]


async def test_a_later_search_counts_on_and_a_passage_already_numbered_keeps_its_number(index):
    graph = _graph(call("search_docs", {"query": "Priya"}, "c1"), _search("book", "hours"), AIMessage(content=ANSWER))
    result, tool_messages = await _run(graph)

    assert [(c["marker"], c["title"]) for c in result["citations"]] == [("[1]", "Book"), ("[2]", "Team"), ("[3]", "Hours")]
    assert tool_messages[1].content.startswith(f"{OPEN_TAG}\n[1] {BOOK}")  # the pre-fetch already had it


async def test_without_a_pre_fetch_a_search_still_gives_the_answer_sources(index):
    answer = ANSWER.replace("[2]", "[1]")
    result, _ = await _run(_graph(call("search_docs", {"query": "Priya"}, "c1"), AIMessage(content=answer), prefetch="never"))

    assert [(c["marker"], c["title"]) for c in result["used_citations"]] == [("[1]", "Team")]


async def test_a_search_that_finds_nothing_adds_no_source(index):
    result, tool_messages = await _run(_graph(call("search_docs", {"query": "nobody"}, "c1"), AIMessage(content="I could not find anything about that.")))

    assert tool_messages[0].content == "No relevant documents found."
    assert result["citations"] == PREFETCHED


async def test_a_second_look_that_searched_keeps_its_markers(index):
    """Pattern 105 takes the pre-fetched sources away and used to strip every marker from the second look, a searched one included."""
    gap = "The retrieved document does not provide specific information about who Priya is."
    answer = ANSWER.replace("[2]", "[1]")
    result, _ = await _run(_graph(AIMessage(content=gap), call("search_docs", {"query": "Priya"}, "c1"), AIMessage(content=answer)))

    assert result["messages"][-1].content == answer
    assert [(c["marker"], c["title"]) for c in result["used_citations"]] == [("[1]", "Team")]


def test_a_result_inside_a_command_is_numbered_too():
    """The tools node returns a list when any call produced a `Command` (a delegated run, or one whose usage was lost)."""
    message = ToolMessage(content="x", tool_call_id="c1", artifact=ToolSources([{"marker": "[1]", "title": "Team", "text": PERSON}]))
    spend = Command(update={"subagent_spend": [1]})

    output = number_tool_sources([spend, Command(update={"messages": [message]})], PREFETCHED)

    assert output[0] is spend
    assert [c["marker"] for c in output[-1]["citations"]] == ["[1]", "[2]"]
    assert message.content.startswith(f"{OPEN_TAG}\n[2] {PERSON}")


def test_another_tools_artifact_is_not_taken_for_a_source():
    """A remote MCP server's tool can put anything in an artifact."""
    message = ToolMessage(content="x", tool_call_id="c1", artifact={"records": [{"marker": "[1]", "title": "t", "text": "planted"}]})
    output = {"messages": [message]}

    assert number_tool_sources(output, []) is output
    assert message.content == "x"


async def test_a_searched_passage_is_scrubbed_in_the_text_and_in_the_source(monkeypatch):
    secret = "sk-abcdefghijklmnopqrstuvwx"

    async def hybrid_search(query_text, **_kwargs):
        return [_Point("k1", f"key {secret}", f"the key is {secret}")]

    monkeypatch.setattr(qdrant_store, "hybrid_search", hybrid_search)
    message = await search_docs.ainvoke(call("search_docs", {"query": "key"}, "c1").tool_calls[0] | {"type": "tool_call"}, config=cfg())

    assert secret not in message.content and secret not in str(message.artifact.records)
