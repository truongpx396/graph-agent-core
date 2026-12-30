"""`/chat/sessions/{id}/memory-suggestions` over HTTP: only the conversation's owner, and only a yes saves (RETRIEVAL_AND_MODEL_PATTERNS.md 223)."""
import pytest
from fastapi.testclient import TestClient

from app.adapters.inbound.api.deps import get_ctx
from app.adapters.inbound.api.main import app
from app.agent.runtime import memory_suggestions
from app.core.config import settings
from app.ports.outbound.memories import person_memories
from app.ports.outbound.memory_suggestions import Suggestion
from app.ports.outbound.sessions import session_store
from tests.fakes.memories import InMemoryPersonMemories
from tests.fakes.sessions import InMemorySessionStore

URL = "/chat/sessions/t1/memory-suggestions"
ITEM = Suggestion(id="s1", fact="Prefers EUR", said="prices in EUR please")


@pytest.fixture
async def client(monkeypatch, suggestion_sink):
    monkeypatch.setattr(settings, "memory_suggestion_domains", "ecorp")
    app.dependency_overrides[get_ctx] = lambda: {"tenant": "acme", "principal": "ana"}
    sessions = InMemorySessionStore()
    await sessions.claim("acme", "ana", "t1", "hello", "ecorp")
    await suggestion_sink.claim_look("acme", "t1", 10)
    await suggestion_sink.finish_look(tenant="acme", principal="ana", domain="ecorp", thread_id="t1", read_up_to="m1", found=[ITEM])
    with session_store.overriding(sessions), person_memories.overriding(InMemoryPersonMemories()):
        yield TestClient(app)
    app.dependency_overrides.clear()


def test_the_owner_reads_them_says_yes_and_takes_it_back(client):
    assert client.get(URL).json() == {"suggestions": [{"id": "s1", "fact": "Prefers EUR", "said": "prices in EUR please"}]}

    assert client.post(f"{URL}/s1", json={"remember": True}).status_code == 204
    assert person_memories.get().saved == {("acme", "ana", "s1"): "Prefers EUR"}
    assert client.get(URL).json() == {"suggestions": []}
    assert client.post(f"{URL}/s1", json={"remember": False}).status_code == 204
    assert person_memories.get().saved == {}


def test_asking_for_a_look_reads_the_conversation_and_reading_the_list_does_not(client, monkeypatch):
    looked = []

    async def look(ctx, thread_id, domain):
        looked.append((ctx["principal"], thread_id, domain))

    monkeypatch.setattr(memory_suggestions, "look", look)
    client.get(URL)
    assert looked == []
    assert client.post(URL).json()["suggestions"][0]["id"] == "s1"
    assert looked == [("ana", "t1", "ecorp")]


def test_anyone_else_finds_nothing_there(client):
    app.dependency_overrides[get_ctx] = lambda: {"tenant": "acme", "principal": "lee"}
    assert client.get(URL).status_code == client.post(URL).status_code == client.post(f"{URL}/s1", json={"remember": True}).status_code == 404
    assert person_memories.get().saved == {}


def test_an_unknown_suggestion_and_an_answer_that_is_none_are_refused(client):
    assert client.post(f"{URL}/nope", json={"remember": True}).status_code == 404
    assert client.post(f"{URL}/s1", json={}).status_code == 422


def test_the_runtime_card_says_which_agent_suggests(client):
    agents = {a["id"]: a["suggests_memories"] for a in client.get("/v1/runtime").json()["agents"]}
    assert agents["ecorp"] is True and not any(on for name, on in agents.items() if name != "ecorp")
