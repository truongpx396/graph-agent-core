"""Autonomous mode never approves a connected-app write (specs/038 FR-030, T051): such a tool acts as a person through their own account, so a
domain cannot list it as auto-approvable (the build stops), and an operator naming every one of them changes nothing."""
import pytest
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, Field

from app.agent.graph.build import GraphDeps, build_graph
from app.agent.runtime import stream as stream_module
from app.domains.shared.app_tools import app_tools
from app.domains.shared.policy import ActionAllowlistPolicy
from app.ports.outbound import idempotency
from app.ports.outbound.connected_apps import AccountRef, ToolSpec, connected_apps
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, queue_llm
from tests.conftest import TEST_CTX
from tests.fakes.connected_apps import FakeConnectedApps
from tests.fakes.tool_call_ledger import InMemoryToolCallLedger


class Draft(BaseModel):
    subject: str = Field(max_length=200)


DRAFT = ToolSpec("MAIL_CREATE_DRAFT", "mail_create_draft", "mail", "Mail", "Create a draft", "Create a draft.", "mutating", Draft,
                 lambda args, account: f"Draft '{args['subject']}' in {account}")
SEND = ToolSpec("MAIL_SEND", "mail_send", "mail", "Mail", "Send an email", "Send an email.", "outward", Draft,
                lambda args, account: f"Send '{args['subject']}' from {account}")
EVERY_WRITE = frozenset({"mail_create_draft", "mail_send"})


@pytest.fixture
def domain():
    fake = FakeConnectedApps([DRAFT, SEND])
    fake.accounts[(TEST_CTX["principal"], "mail")] = AccountRef("conn-1", "mail", "personal", TEST_CTX["principal"], "ana@example.com")
    with connected_apps.overriding(fake), idempotency.tool_call_ledger.overriding(InMemoryToolCallLedger()):
        built = app_tools(["mail"], ActionAllowlistPolicy(EVERY_WRITE))
        yield Domain(built.tools, built.capabilities), fake


def manifest(listed=()):
    return AgentManifest(name="mailer", system_prompt="You send mail.", prefetch="never", suggest_followups=False, auto_approvable=listed)


def test_a_domain_cannot_list_a_connected_app_write_as_auto_approvable(domain):
    with pytest.raises(ValueError, match="connected-app tool"):
        build_graph(manifest(("mail_create_draft",)), domain[0], GraphDeps(llm=queue_llm()), auto_approve_tools=EVERY_WRITE)


@pytest.mark.parametrize("tool_name", sorted(EVERY_WRITE))
async def test_an_autonomous_turn_still_asks_before_each_connected_app_write(domain, monkeypatch, tool_name):
    plugin, fake = domain
    compiled = build_graph(manifest(), plugin, GraphDeps(llm=queue_llm(call(tool_name, {"subject": "Hi"}, "c1"))), MemorySaver(),
                           auto_approve_tools=EVERY_WRITE)

    async def this_graph(*args, **kwargs):
        return compiled

    monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)

    events = [e async for e in stream_module.astream_events_turn("draft a hello", "t-auto", TEST_CTX, autonomous=True)]

    assert events[-1]["type"] == "approval_required" and fake.calls == []
