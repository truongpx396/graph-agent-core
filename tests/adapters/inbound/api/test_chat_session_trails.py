"""`GET /chat/sessions/{thread_id}/messages` brings back each answer's trail: what it showed while it ran (CHANNEL_PATTERNS.md 167). The keeping is
`tests/agent/runtime/test_answer_trails.py`'s."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import chat as chat_router
from app.core import metrics
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX, metric_value
from tests.fakes.sessions import InMemorySessionStore

TENANT = TEST_CTX["tenant"]
USAGE = {"type": "usage", "model": "gemini-3-flash-preview", "route": "medium", "input_tokens": 60000, "output_tokens": 5700,
         "cached_input_tokens": 18000, "cost_usd": 0.03, "model_calls": 4}
STEP = {"call_id": "c1", "tool": "create_ticket", "label": "Create a support ticket", "subject": "Order 5521 never arrived", "tier": "mutating",
        "subagent": None, "parent_call_id": None, "auto_approved": False, "outcome": "ok", "duration_ms": 600, "summary": "Ticket #88 created"}
TRAIL = {"steps": [STEP], "worked_ms": 17000, "usage": USAGE}


@pytest.fixture(autouse=True)
def conversation(monkeypatch):
    sessions = InMemorySessionStore()
    sessions.add("mine", tenant=TENANT, principal=TEST_CTX["principal"])
    messages = [
        {"index": 0, "role": "user", "text": "order 5521?"},
        {"index": 1, "role": "assistant", "text": "I opened ticket #88.", "message_id": "a1"},
        {"index": 2, "role": "user", "text": "thanks"},
        {"index": 3, "role": "assistant", "text": "You're welcome.", "message_id": "a2"},
    ]

    async def replay(thread_id, *, limit=None, before=None):
        return [dict(m) for m in messages]

    monkeypatch.setattr(chat_router, "get_session_messages", replay)
    with session_store.overriding(sessions):
        yield


@pytest.fixture
async def client():
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    app.dependency_overrides[deps.get_domain] = lambda: "ecorp"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def test_an_answer_comes_back_with_the_steps_worked_time_and_usage_it_showed(client, answer_trail_sink):
    await answer_trail_sink.keep(TENANT, "mine", "a1", TRAIL)

    question, answer, _, later = (await client.get("/chat/sessions/mine/messages")).json()

    assert answer["trail"] == {"steps": [{key: value for key, value in STEP.items() if value is not None}], "worked_ms": 17000, "usage": USAGE}
    assert "trail" not in question and "trail" not in later, "a question has none, and an answer kept before trails were has none either"


async def test_another_tenants_trail_for_the_same_conversation_id_is_never_shown(client, answer_trail_sink):
    await answer_trail_sink.keep("another-tenant", "mine", "a1", TRAIL)

    assert all("trail" not in message for message in (await client.get("/chat/sessions/mine/messages")).json())


async def test_a_trail_in_a_shape_this_build_cannot_read_is_left_out_and_the_transcript_still_opens(client, answer_trail_sink):
    await answer_trail_sink.keep(TENANT, "mine", "a1", {"steps": "not a list"})
    await answer_trail_sink.keep(TENANT, "mine", "a2", TRAIL)
    before = metric_value(metrics.agent_answer_trail_failed_total, op="read")

    response = await client.get("/chat/sessions/mine/messages")

    assert response.status_code == 200
    _, broken, _, fine = response.json()
    assert "trail" not in broken and fine["trail"]["worked_ms"] == 17000
    assert metric_value(metrics.agent_answer_trail_failed_total, op="read") == before + 1
