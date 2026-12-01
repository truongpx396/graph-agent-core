"""Autonomous mode on the REAL checkpointer (GRAPH_PATTERNS.md pattern 134).

The gate runs again when a pause is resumed, and its answer must still be the one `agent` checkpointed with the calls. The in-memory saver cannot
prove that for the one production uses. Needs Docker (self-skips without it).
"""
import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.adapters.outbound.postgres import checkpointing as pg_checkpointing
from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import core as agent_module
from app.agent.runtime import stream as stream_module
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, queue_llm
from tests.conftest import TEST_CTX
from tests.containers import ensure_postgres

pytestmark = pytest.mark.integration

RAN: list[str] = []


@tool
async def note_it(text: str) -> str:
    """Add a note."""
    RAN.append(text)
    return "noted"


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


async def test_a_listed_write_runs_unasked_and_a_pause_stays_a_persons(saver, monkeypatch):
    manifest = AgentManifest(name="notes", system_prompt="You keep notes.", prefetch="never", suggest_followups=False, auto_approvable=("note_it",))
    current: dict[str, object] = {}

    def use(*replies, operator):
        domain = Domain([note_it], {"note_it": "mutating"})
        current["graph"] = build_graph(manifest, domain, GraphDeps(llm=queue_llm(*replies)), saver, auto_approve_tools=operator)

    async def init_graph_async():
        return current["graph"]

    monkeypatch.setattr(agent_module, "init_graph_async", init_graph_async)
    RAN.clear()

    async def say(thread):
        return [e async for e in stream_module.astream_events_turn("note it", thread, TEST_CTX, autonomous=True)]

    use(call("note_it", {"text": "unasked"}, "c1"), AIMessage(content="Written down for you."), operator=frozenset({"note_it"}))
    assert (await say(f"auto-{uuid.uuid4().hex}"))[-1]["type"] == "done"
    assert RAN == ["unasked"]

    thread = f"auto-{uuid.uuid4().hex}"
    use(call("note_it", {"text": "asked"}, "c2"), operator=frozenset())
    assert (await say(thread))[-1]["type"] == "approval_required"
    # The operator turns the tool on while the card is waiting, and the person rejects.
    use(AIMessage(content="Then it is not written."), operator=frozenset({"note_it"}))
    events = [e async for e in stream_module.astream_events_resume(thread, approved=False, ctx=TEST_CTX)]

    assert events[-1]["type"] == "done"
    assert RAN == ["unasked"]
