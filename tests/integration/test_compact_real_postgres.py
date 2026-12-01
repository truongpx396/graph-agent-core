"""`/compact` on the REAL checkpointer, straight to Postgres (GRAPH_PATTERNS.md pattern 133).

It writes a thread outside a run (`aupdate_state` with `as_node`) and relies on two things the in-memory saver cannot prove for the one production
uses: nothing is left pending, and a marker given a removed message's id takes that message's place. Needs Docker (self-skips without it).
"""
import uuid

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.adapters.outbound.postgres import checkpointing as pg_checkpointing
from app.agent.graph.build import GraphDeps
from app.agent.runtime import compact as compact_module
from app.agent.runtime import core as agent_module
from app.agent.runtime import stream as stream_module
from tests.agent.fakes import queue_llm
from tests.conftest import TEST_CTX
from tests.containers import ensure_postgres
from tests.ecorp import build_graph

pytestmark = pytest.mark.integration


@pytest.fixture
def postgres() -> dict[str, str]:
    return ensure_postgres()  # sync: it runs its own event loop to prepare the database


@pytest.fixture
async def saver(postgres, monkeypatch):
    monkeypatch.setattr(pg_checkpointing, "CHECKPOINTER_DATABASE_URL", postgres["checkpointer_database_url"])
    adapter = pg_checkpointing.PgCheckpointing()
    await adapter.open()
    yield adapter._saver
    await adapter.close()


async def test_a_compacted_thread_has_nothing_pending_and_goes_on(saver, monkeypatch):
    replies = ["The first answer, long enough to stand.", "The second answer, long enough to stand.", "A summary.", "The third answer, long enough to stand."]
    graph = build_graph(GraphDeps(llm=queue_llm(*(AIMessage(content=reply) for reply in replies))), checkpointer=saver)

    async def fake_init_graph_async():
        return graph

    monkeypatch.setattr(agent_module, "init_graph_async", fake_init_graph_async)
    thread = f"compact-{uuid.uuid4().hex}"
    config = {"configurable": {"thread_id": thread}}

    async def say(text):
        return [e async for e in stream_module.astream_events_turn(text, thread, TEST_CTX)]

    assert (await say("first"))[-1]["type"] == "done"
    assert (await say("second"))[-1]["type"] == "done"

    events = [e async for e in compact_module.astream_events_compact(thread, TEST_CTX)]

    assert [e["type"] for e in events] == ["compacted", "system_note", "done"]
    state = await graph.aget_state(config)
    assert state.next == ()
    assert state.values["history_summary"] == "A summary."
    kinds = [m.type for m in state.values["messages"]]
    assert kinds.index("human") > 0 and kinds[-1] == "ai", f"the marker took the removed question's place, not the end: {kinds}"
    assert [m.content for m in state.values["messages"] if isinstance(m, HumanMessage)] == ["second"]

    assert (await say("third"))[-1]["type"] == "done"
    state = await graph.aget_state(config)
    assert [m.content for m in state.values["messages"] if isinstance(m, HumanMessage)] == ["second", "third"]
