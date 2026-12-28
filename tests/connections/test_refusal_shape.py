"""The refusal a client turns into a connect card (specs/038 US4, T060; contracts/http-api.md): through the real package, a call with no account,
or one that needs reconnecting, answers exactly the refusal object and reaches no provider; the `tool_end` event carries it as `connect`."""
import json

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import stream as stream_module
from app.connections_integration.adapter import PackageConnectedApps
from app.domains.shared.app_tools import app_tools, connect_prompt
from app.domains.shared.policy import ActionAllowlistPolicy
from app.ports.outbound.connected_apps import connected_apps
from app.ports.outbound.domains import AgentManifest, ConnectPrompt
from connected_apps import runner
from tests.agent.fakes import Domain, call, queue_llm
from tests.connections.memory_world import configure, connect

ANA = {"tenant": "acme", "principal": "ana", "claims": {}}
POLICY = ActionAllowlistPolicy(frozenset({"mail_search", "mail_send"}))


@pytest.fixture
def world(monkeypatch):
    memory, _ = configure(monkeypatch)
    reached: list[str] = []

    async def provider(credential, args, transport, timeout, key):
        reached.append(credential)
        return "results"

    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEARCH", provider)
    with connected_apps.overriding(PackageConnectedApps()):
        yield memory, reached


async def search(config=None):
    tool = {t.name: t for t in app_tools(["mail"], POLICY).tools}["mail_search"]
    message = await tool.ainvoke({"name": "mail_search", "args": {"query": "invoice"}, "id": "c1", "type": "tool_call"},
                                 config=config or {"configurable": {"ctx": ANA, "thread_id": "t"}})
    return message.content


async def test_no_account_is_exactly_the_refusal_object_and_reaches_no_provider(world):
    _, reached = world

    result = json.loads(await search())

    assert result == {"connected_apps_refusal": {"kind": "not_connected", "app": "mail", "app_name": "Mail",
                                                 "message": "Mail is not connected for you or your team. Connect an account on the Apps page, then ask again."}}
    assert reached == []


async def test_an_account_that_needs_reconnecting_is_the_refusal_object_and_reaches_no_provider(world):
    memory, reached = world
    connection = await connect(memory, owner="ana")
    memory.rows[connection.id]["status"] = "needs_reconnect"

    result = json.loads(await search())

    assert set(result) == {"connected_apps_refusal"} and set(result["connected_apps_refusal"]) == {"kind", "app", "app_name", "message"}
    assert result["connected_apps_refusal"]["kind"] == "needs_reconnect" and reached == []


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ('{"connected_apps_refusal": {"kind": "not_connected", "app": "mail", "app_name": "Mail", "message": "m"}}',
         ConnectPrompt("not_connected", "mail", "Mail", "m")),
        ('{"connected_apps_refusal": {"kind": "needs_reconnect", "app": "mail", "app_name": "Mail", "message": "m"}}',
         ConnectPrompt("needs_reconnect", "mail", "Mail", "m")),
        ('{"connected_apps_refusal": {"kind": "account_changed", "app": "mail", "app_name": "Mail", "message": "m"}}', None),
        ('{"connected_apps_refusal": "not an object"}', None),
        ('{"connected_apps_refusal": {"kind": "not_connected"', None),
        ("3 messages about connected_apps_refusal", None),
    ],
    ids=["not connected", "needs reconnect", "another refusal", "malformed", "cut short", "plain text"],
)
def test_only_the_two_connect_refusals_make_a_card(result, expected):
    assert connect_prompt(result) == expected


async def test_the_tool_end_event_carries_the_card_and_the_step_is_refused(world, monkeypatch):
    built = app_tools(["mail"], POLICY)
    manifest = AgentManifest(name="mailer", system_prompt="You read mail.", prefetch="never", suggest_followups=False)

    class AppDomain(Domain):
        def tool_display(self):
            return built.display

    compiled = build_graph(manifest, AppDomain(built.tools, built.capabilities),
                           GraphDeps(llm=queue_llm(call("mail_search", {"query": "invoice"}, "c1"), AIMessage(content="Connect Mail first, then ask me again."))),
                           MemorySaver())

    async def this_graph(*args, **kwargs):
        return compiled

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)

    events = [e async for e in stream_module.astream_events_turn("find the invoice", "t-connect", ANA)]

    end = next(e for e in events if e["type"] == "tool_end")
    assert end["outcome"] == "refused" and end["kind"] == "blocked"
    assert end["connect"] == {"kind": "not_connected", "app": "mail", "app_name": "Mail",
                              "message": "Mail is not connected for you or your team. Connect an account on the Apps page, then ask again."}
