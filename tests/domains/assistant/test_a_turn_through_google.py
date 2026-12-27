"""A whole turn of the assistant against a stand-in Google: the real graph, the real tools, the real package and its store in memory. Only Google, the
model and Postgres are not real, so what each layer's own tests assume of the next is checked here (specs/038 quickstart V6)."""
import json

import httpx
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import stream as stream_module
from app.connections_integration.adapter import PackageConnectedApps
from app.domains.assistant.domain import ASSISTANT_DOMAIN_PLUGIN, ASSISTANT_MANIFEST
from app.ports.outbound import idempotency
from app.ports.outbound.connected_apps import connected_apps
from connected_apps.catalog import OAuth2Method, registry
from tests.agent.fakes import call, queue_llm
from tests.conftest import TEST_CTX
from tests.connections.memory_world import configure, connect
from tests.fakes.tool_call_ledger import InMemoryToolCallLedger

SCOPES = tuple(scope for entry in registry.all_apps() if isinstance(entry.method, OAuth2Method) for scope in entry.method.scopes)
REAL_APPS = registry.all_apps()
BOOK = {"title": "Call", "start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00", "attendees": ["bao@example.com"]}


class Google:
    """One calendar. `lose` drops the answer to the next insert after it was made, as a broken connection does."""

    def __init__(self) -> None:
        self.events: dict[str, dict] = {}
        self.inserts = 0
        self.lose = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/events"):
            self.inserts += 1
            event = json.loads(request.content)
            if event["id"] in self.events:
                return httpx.Response(409, json={"error": {"errors": [{"reason": "duplicate"}]}})
            self.events[event["id"]] = event
            if self.lose:
                self.lose = False
                raise httpx.ReadTimeout("gone")
            return httpx.Response(200, json=event)
        if found := self.events.get(request.url.path.rsplit("/", 1)[1]):
            return httpx.Response(200, json=found)
        return httpx.Response(200, json={"timeZone": "Asia/Ho_Chi_Minh", "items": list(self.events.values())})


@pytest.fixture
async def google(monkeypatch):
    found = Google()
    memory, _ = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="gmail,googlecalendar")
    monkeypatch.setattr(registry, "_APPS", REAL_APPS)
    await connect(memory, app="googlecalendar", owner=TEST_CTX["principal"], tenant=TEST_CTX["tenant"], granted=SCOPES)
    with connected_apps.overriding(PackageConnectedApps()), idempotency.tool_call_ledger.overriding(InMemoryToolCallLedger()):
        yield found


def conversation(monkeypatch, *replies):
    compiled = build_graph(ASSISTANT_MANIFEST, ASSISTANT_DOMAIN_PLUGIN, GraphDeps(llm=queue_llm(*replies)), MemorySaver())

    async def this_graph(*args, **kwargs):
        return compiled

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)

    async def say(text):
        return [e async for e in stream_module.astream_events_turn(text, "t-1", TEST_CTX)]

    async def approve():
        return [e async for e in stream_module.astream_events_resume("t-1", approved=True, ctx=TEST_CTX)]

    async def results():
        state = await compiled.aget_state({"configurable": {"thread_id": "t-1"}})
        return [m.content for m in state.values["messages"] if m.type == "tool"]

    return say, approve, results


async def test_it_reads_the_calendar_then_books_once_the_person_approves(google, monkeypatch):
    say, approve, results = conversation(
        monkeypatch, call("gcal_list_events", {}, "c1"), call("gcal_create_event", BOOK, "c2"), AIMessage(content="The call with Bao is on Monday at 10."))

    pause = (await say("Put a 30 minute call with bao@example.com on Monday at 10"))[-1]

    assert pause["type"] == "approval_required" and google.inserts == 0
    rows = {row["label"]: row["value"] for row in pause["items"][0]["fields"]}
    assert rows == {"Account": "ana@example.com", "Event": "Call", "When": "Mon 28 Dec 2026 10:00 to Mon 28 Dec 2026 10:30", "Guests": "bao@example.com"}
    assert "Asia/Ho_Chi_Minh" in (await results())[0]

    assert (await approve())[-1]["type"] == "done"
    [event] = google.events.values()
    assert event["start"]["dateTime"] == "2026-12-28T10:00:00+07:00" and google.inserts == 1


async def test_a_lost_answer_tells_the_agent_to_look_before_it_tries_again(google, monkeypatch):
    """Before, a broken connection reached the model as "Tool failed (ReadTimeout). Try a different approach": an invitation to book it twice."""
    google.lose = True
    say, approve, results = conversation(monkeypatch, call("gcal_create_event", BOOK, "c2"), AIMessage(content="I could not confirm it; I will check."))
    await say("Book it")

    await approve()

    assert "may already have been applied" in (await results())[-1] and len(google.events) == 1


async def test_the_same_call_delivered_again_after_a_crash_books_nothing_new(google, monkeypatch):
    """The first layer is gone (a ledger that lost the row, as when the worker died before writing it), so this is Google refusing the second insert."""
    create = next(tool for tool in ASSISTANT_DOMAIN_PLUGIN.tools() if tool.name == "gcal_create_event")
    account = (await connected_apps.get().account_for(TEST_CTX, "googlecalendar")).as_record()
    config = {"configurable": {"ctx": TEST_CTX, "thread_id": "t-1", "connected_app_accounts": {"c2": account}}}

    answers = []
    for _ in range(2):
        with idempotency.tool_call_ledger.overriding(InMemoryToolCallLedger()):
            answers.append((await create.ainvoke({"name": create.name, "args": BOOK, "id": "c2", "type": "tool_call"}, config=config)).content)

    assert google.inserts == 2 and len(google.events) == 1 and answers[0] == answers[1]
