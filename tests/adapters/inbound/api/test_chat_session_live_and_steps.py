"""`GET /chat/sessions/{thread_id}/live` and `.../steps`: someone who did not start a turn can watch it, and see how far its playbook has got.

Found live: a system run's request id went only to the pipeline that started it, so the team saw nothing in the conversation until the run ended
(RUNTIME_PATTERNS.md 165). The steps are docs/CHANNEL_PATTERNS.md 166. Both are reads, behind the same boundary as the transcript."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import chat as chat_router
from app.ports.outbound.jobs import TurnInFlight, turn_queue
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX
from tests.fakes.sessions import InMemorySessionStore


class _Queue:
    def __init__(self):
        self.turns: dict[str, TurnInFlight] = {}
        self.asked: list[str] = []

    async def turn_in_flight(self, thread_id):
        self.asked.append(thread_id)
        return self.turns.get(thread_id)


@pytest.fixture
def queue():
    store = InMemorySessionStore()
    store.add("mine", tenant=TEST_CTX["tenant"], principal=TEST_CTX["principal"])
    store.add("theirs", tenant=TEST_CTX["tenant"], principal="someone-else")
    fake = _Queue()
    with turn_queue.overriding(fake), session_store.overriding(store):
        yield fake


@pytest.fixture
async def client(queue):
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: TEST_CTX
    app.dependency_overrides[deps.get_domain] = lambda: "ecorp"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def test_a_running_turn_is_named_so_its_events_can_be_read(client, queue):
    queue.turns["mine"] = TurnInFlight(request_id="r-1", running=True)

    response = await client.get("/chat/sessions/mine/live")

    assert response.status_code == 200 and response.json() == {"request_id": "r-1"}


async def test_a_job_still_queued_is_not_named_since_a_reader_from_its_start_would_withdraw_it(client, queue):
    queue.turns["mine"] = TurnInFlight(request_id="r-1", running=False)

    assert (await client.get("/chat/sessions/mine/live")).json() is None


async def test_nothing_running_is_null(client):
    assert (await client.get("/chat/sessions/mine/live")).json() is None


@pytest.mark.parametrize("route", ["live", "steps"])
async def test_a_conversation_the_caller_may_not_read_is_a_404_and_the_queue_is_not_asked(client, queue, route):
    queue.turns["theirs"] = TurnInFlight(request_id="r-9", running=True)

    response = await client.get(f"/chat/sessions/theirs/{route}")

    assert response.status_code == 404 and queue.asked == []


async def test_the_steps_are_read_with_whether_a_turn_is_in_flight(client, queue, monkeypatch):
    asked = []

    async def progress(thread_id, domain, *, in_flight):
        asked.append((thread_id, domain, in_flight))
        step = {"title": "Read it", "tools": [{"name": "read_mail", "label": "Read the email"}], "status": "done"}
        return {"skill": "mail-customer-complaint", "loaded": True, "also_loaded": [], "phase": "running", "steps": [step]}

    monkeypatch.setattr(chat_router, "get_playbook_progress", progress)
    queue.turns["mine"] = TurnInFlight(request_id="r-1", running=False)  # queued counts: the playbook is not over

    response = await client.get("/chat/sessions/mine/steps")

    assert response.status_code == 200
    # What the route adds to a stub that knows nothing of them: a tool no call of which ran, no calls, no condition.
    assert response.json()["steps"] == [
        {"title": "Read it", "when": None, "tools": [{"name": "read_mail", "label": "Read the email", "state": "not_run", "count": 0}], "calls": [], "status": "done"}
    ]
    assert asked == [("mine", "ecorp", True)]


async def test_a_conversation_that_follows_no_playbook_has_null_steps(client, monkeypatch):
    async def none(thread_id, domain, *, in_flight):
        return None

    monkeypatch.setattr(chat_router, "get_playbook_progress", none)

    assert (await client.get("/chat/sessions/mine/steps")).json() is None
