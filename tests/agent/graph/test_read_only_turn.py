"""A read-only turn (`ChatRequest.read_only`, pattern 122): the model is offered only tools that read, and a call to any other never runs.

A real graph with a scripted model, which does what a model may do however it was bound: ask for a tool it was never given.
"""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.agent.graph.build import GraphDeps
from app.agent.graph.hitl import paused_approval_async
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, cfg, orphan_tool_call_ids, queue_llm
from tests.ecorp import build_graph

ANSWER = "I cannot change anything in read-only mode, so nothing was saved."
RAN: list[str] = []


@tool
async def look_up(topic: str) -> str:
    """Look a topic up."""
    RAN.append("look_up")
    return f"found {topic}"


@tool
async def remember(content: str) -> str:
    """Save a fact."""
    RAN.append("remember")
    return "saved"


def _graph(*replies, bound=None, **kwargs):
    domain = Domain([look_up, remember], {"look_up": "read_only", "remember": "mutating"})
    manifest = AgentManifest(name="shelf", system_prompt="You look things up.", prefetch="never", suggest_followups=False)
    model = queue_llm(*replies)

    def factory(tools):
        if bound is not None:
            bound.append([t.name for t in tools])
        return model

    return build_graph(GraphDeps(llm_factory=factory), manifest=manifest, domain=domain, **kwargs)


def _ask(text="remember that I like tea", **state):
    return {"messages": [HumanMessage(content=text)], "require_approval": False, "read_only": True, **state}


async def test_the_read_only_model_is_bound_to_the_reading_tools_alone():
    bound: list[list[str]] = []

    _graph(AIMessage(content=ANSWER), bound=bound)

    assert bound == [["look_up", "remember"], ["look_up"]]  # the usual client, then the read-only one


async def test_a_write_the_model_asks_for_anyway_is_rejected_without_a_pause_or_a_run():
    RAN.clear()
    graph = _graph(call("remember", {"content": "tea"}, "c1"), AIMessage(content=ANSWER), checkpointer=MemorySaver())
    config = cfg()

    state = await graph.ainvoke(_ask(), config)

    assert RAN == [] and await paused_approval_async(graph, config) is None
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "c1" for m in state["messages"])
    assert not orphan_tool_call_ids(state["messages"])
    # "remember that ..." does not make the answer owe a `remember` call it was never offered.
    assert state["messages"][-1].content == ANSWER


async def test_the_same_write_still_pauses_for_approval_in_an_ordinary_turn():
    graph = _graph(call("remember", {"content": "tea"}, "c1"), checkpointer=MemorySaver())
    config = cfg()

    await graph.ainvoke(_ask(read_only=False), config)

    assert (await paused_approval_async(graph, config))["tool_calls"][0]["name"] == "remember"


async def test_a_read_only_turn_stays_read_only_after_a_pause_is_answered():
    RAN.clear()
    graph = _graph(
        call("look_up", {"topic": "tea"}, "c1"), call("remember", {"content": "tea"}, "c2"), AIMessage(content=ANSWER), checkpointer=MemorySaver()
    )
    config = cfg()
    await graph.ainvoke(_ask("look tea up, then remember it", require_approval=True), config)

    await graph.ainvoke(Command(resume=True), config)

    assert RAN == ["look_up"] and await paused_approval_async(graph, config) is None


async def test_a_read_only_answer_is_never_cached_for_a_turn_that_could_do_more():
    stored: list[str] = []

    async def cache_set(ctx, question, answer, citations, scope=None):
        stored.append(answer)

    async def cache_get(ctx, question):
        return None

    domain = Domain([look_up], {"look_up": "read_only"})
    manifest = AgentManifest(name="shelf", system_prompt="You look things up.", prefetch="never", suggest_followups=False)
    graph = build_graph(GraphDeps(llm=queue_llm(AIMessage(content=ANSWER), AIMessage(content=ANSWER)), cache_get=cache_get, cache_set=cache_set), manifest=manifest, domain=domain)

    await graph.ainvoke(_ask("what is tea"), cfg())
    assert stored == []
    await graph.ainvoke(_ask("what is tea", read_only=False), cfg())

    assert stored == [ANSWER]
