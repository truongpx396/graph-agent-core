"""A connected-app write through the real graph (specs/038 US3, T050): it pauses with a card that names the account it will use, the account is
part of what was approved, approval runs it once on that account, and an account that changed before the approval runs nothing.

Real graphs, a real checkpointer in memory, a scripted model, turns driven through `astream_events_turn` as the worker drives them; the port is
the fake (the package's own re-check is packages/connections/tests/test_runner.py's).
"""
import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, Field

from app.agent.graph.build import GraphDeps, build_graph
from app.agent.graph.messages import NOT_RUN
from app.agent.runtime import stream as stream_module
from app.core import metrics
from app.domains.shared.app_tools import app_tools
from app.domains.shared.policy import ActionAllowlistPolicy
from app.ports.outbound import idempotency
from app.ports.outbound.connected_apps import (
    ACCOUNT_ARG,
    AccountRef,
    Refusal,
    ToolSpec,
    connected_apps,
)
from app.ports.outbound.domains import AgentManifest
from tests.agent.fakes import Domain, call, queue_llm
from tests.conftest import TEST_CTX, metric_value
from tests.fakes.connected_apps import FakeConnectedApps
from tests.fakes.tool_call_ledger import InMemoryToolCallLedger

DONE = "The email is on its way to Bo now."


class Search(BaseModel):
    query: str = Field(max_length=100)


class Send(BaseModel):
    to: str = Field(max_length=200)
    subject: str = Field(max_length=200)


class Post(BaseModel):
    text: str = Field(max_length=200)


SEARCH = ToolSpec("MAIL_SEARCH", "mail_search", "mail", "Mail", "Search", "Search the mailbox.", "read_only", Search, None)
SEND = ToolSpec("MAIL_SEND", "mail_send", "mail", "Mail", "Send an email", "Send an email.", "outward", Send,
                lambda args, account: f"Send '{args['subject']}' to {args['to']} from {account}")
CHAT_POST = ToolSpec("CHAT_POST", "chat_post", "chat", "Chat", "Post a message", "Post a message.", "outward", Post, lambda args, account: f"Post as {account}")
ANA = AccountRef("conn-ana", "mail", "personal", TEST_CTX["principal"], "ana@example.com")
TEAM = AccountRef("conn-team", "mail", "team", None, "team@example.com")
SEND_HI = {"to": "bo@example.com", "subject": "Hi"}


class AppDomain(Domain):
    def __init__(self, built):
        super().__init__(built.tools, built.capabilities)
        self._display = built.display

    def tool_display(self):
        return dict(self._display)


@pytest.fixture
def fake():
    found = FakeConnectedApps([SEARCH, SEND, CHAT_POST])
    found.accounts[(TEST_CTX["principal"], "mail")] = ANA
    with connected_apps.overriding(found), idempotency.tool_call_ledger.overriding(InMemoryToolCallLedger()):
        yield found


def graph(*replies, checkpointer=None):
    built = app_tools(["mail", "chat"], ActionAllowlistPolicy(frozenset({"mail_search", "mail_send", "chat_post"})))
    manifest = AgentManifest(name="mailer", system_prompt="You send mail.", prefetch="never", suggest_followups=False)
    return build_graph(manifest, AppDomain(built), GraphDeps(llm=queue_llm(*replies)), checkpointer or MemorySaver())


@pytest.fixture
def drive(monkeypatch):
    def bind(compiled, thread="mail-thread"):
        async def this_graph(*args, **kwargs):
            return compiled

        monkeypatch.setattr(stream_module.runtime_module, "init_graph_async", this_graph)

        async def turn(text="send Bo a hello"):
            return [e async for e in stream_module.astream_events_turn(text, thread, TEST_CTX)]

        async def answer(approved, ctx=TEST_CTX):
            return [e async for e in stream_module.astream_events_resume(thread, approved=approved, ctx=ctx)]

        return turn, answer

    return bind


def paused(events) -> dict:
    assert events[-1]["type"] == "approval_required", [e["type"] for e in events]
    return events[-1]


async def test_the_write_pauses_with_a_card_naming_the_account_it_will_use(fake, drive):
    turn, _ = drive(graph(call("mail_send", SEND_HI, "c1")))

    pause = paused(await turn())

    item = pause["items"][0]
    assert item["effect"] == "Send 'Hi' to bo@example.com from ana@example.com" and item["tier"] == "outward"
    # This app lays out no rows, so its sentence is one: a card with rows shows no sentence, and "Account" alone says nothing of what is approved.
    assert item["fields"] == [{"label": "Account", "value": "ana@example.com"}, {"label": "Action", "value": item["effect"]}]
    assert pause["tool_calls"][0]["args"][ACCOUNT_ARG] == "ana@example.com"
    assert fake.calls == []


async def test_the_account_is_part_of_what_was_approved(fake, drive):
    turn, _ = drive(graph(call("mail_send", SEND_HI, "c1")), thread="ana")
    with_ana = paused(await turn())["approval_id"]

    fake.accounts[(TEST_CTX["principal"], "mail")] = TEAM
    turn, _ = drive(graph(call("mail_send", SEND_HI, "c1")), thread="team")
    with_team = paused(await turn())["approval_id"]

    assert with_ana != with_team


async def test_the_card_says_when_it_is_the_teams_account(fake, drive):
    fake.accounts[(TEST_CTX["principal"], "mail")] = TEAM
    turn, _ = drive(graph(call("mail_send", SEND_HI, "c1")))

    item = paused(await turn())["items"][0]

    assert item["effect"] == "Send 'Hi' to bo@example.com from the team's account team@example.com"
    assert item["fields"][0] == {"label": "Account", "value": "the team's account team@example.com"}


async def test_approval_runs_it_once_on_the_account_shown(fake, drive):
    turn, answer = drive(graph(call("mail_send", SEND_HI, "c1"), AIMessage(content=DONE)))
    paused(await turn())

    events = await answer(True)

    assert events[-1]["type"] == "done"
    assert fake.calls == [(TEST_CTX["principal"], "MAIL_SEND", SEND_HI, ANA)]


async def test_an_account_changed_before_the_approval_runs_nothing(fake, drive):
    compiled = graph(call("mail_send", SEND_HI, "c1"), AIMessage(content="It was not sent; the account changed."))
    turn, answer = drive(compiled)
    paused(await turn())
    fake.accounts[(TEST_CTX["principal"], "mail")] = TEAM  # the person made another account the one in use

    await answer(True)

    state = await compiled.aget_state({"configurable": {"thread_id": "mail-thread"}})
    result = next(m for m in state.values["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "c1")
    assert json.loads(result.content)["connected_apps_refusal"]["kind"] == "account_changed" and fake.calls == []


def results(state) -> dict[str, ToolMessage]:
    return {m.tool_call_id: m for m in state.values["messages"] if isinstance(m, ToolMessage)}


@pytest.mark.parametrize("kind", ["not_connected", "needs_reconnect"])
async def test_a_write_with_no_account_asks_nobody_and_shows_the_connect_card(fake, drive, kind):
    """An approval of it could run nothing: the person was asked, clicked, and only then told to connect (seen live on Telegram, 2026-12-28)."""
    fake.accounts[(TEST_CTX["principal"], "mail")] = Refusal(kind, "mail", "Mail", "Connect Mail first.")
    before = metric_value(metrics.agent_unrunnable_app_write_total)
    compiled = graph(call("mail_send", SEND_HI, "c1"), AIMessage(content="Mail has to be connected first."))
    turn, _ = drive(compiled)

    events = await turn()

    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "approval_required"]
    start, end = (next(e for e in events if e["type"] == name) for name in ("tool_start", "tool_end"))
    assert (start["call_id"], start["tool"], start["args"], start["tier"]) == ("c1", "mail_send", SEND_HI, "outward")
    assert (end["call_id"], end["outcome"], end["kind"]) == ("c1", "refused", "blocked")
    assert end["connect"] == {"kind": kind, "app": "mail", "app_name": "Mail", "message": "Connect Mail first."}
    result = results(await compiled.aget_state({"configurable": {"thread_id": "mail-thread"}}))["c1"]
    assert json.loads(result.content)["connected_apps_refusal"]["kind"] == kind and result.artifact == NOT_RUN
    assert fake.calls == [] and metric_value(metrics.agent_unrunnable_app_write_total) == before + 1


async def test_a_batch_with_one_write_that_has_no_account_runs_none_of_it_and_the_other_write_still_waits_for_a_person(fake, drive):
    """The other write must neither run unasked nor be lost: it is told why it did not run, and asked for again it pauses like any other."""
    both = AIMessage(content="", tool_calls=[
        {"name": "mail_send", "args": SEND_HI, "id": "c1", "type": "tool_call"},
        {"name": "chat_post", "args": {"text": "hi"}, "id": "c2", "type": "tool_call"},
    ])
    compiled = graph(both, call("mail_send", SEND_HI, "c3"), AIMessage(content=DONE))
    turn, answer = drive(compiled)

    events = await turn()

    pause = paused(events)
    assert [c["name"] for c in pause["tool_calls"]] == ["mail_send"] and pause["tool_calls"][0]["args"][ACCOUNT_ARG] == "ana@example.com"
    assert fake.calls == []
    assert [e["connect"]["app"] for e in events if e["type"] == "tool_end"] == ["chat"]
    told = results(await compiled.aget_state({"configurable": {"thread_id": "mail-thread"}}))
    assert "did not run" in told["c1"].content and "connected_apps_refusal" in told["c2"].content

    assert (await answer(True))[-1]["type"] == "done"
    assert [c[1] for c in fake.calls] == ["MAIL_SEND"]


async def test_a_write_its_tool_would_refuse_is_corrected_before_a_person_is_asked(fake, drive):
    """Live, a spreadsheet's cells came one list too deep: the person approved, and only then did the tool say the arguments were wrong."""
    wrong = {"to": "bo@example.com", "subject": "x" * 201}
    compiled = graph(call("mail_send", wrong, "c1"), call("mail_send", SEND_HI, "c2"), AIMessage(content=DONE))
    turn, answer = drive(compiled)

    events = await turn()

    assert [c["args"]["subject"] for c in paused(events)["tool_calls"]] == ["Hi"] and not [e for e in events if e["type"] == "tool_end"]
    told = results(await compiled.aget_state({"configurable": {"thread_id": "mail-thread"}}))["c1"].content
    assert "the person was not asked" in told and "subject: String should have at most 200 characters" in told and "xxx" not in told
    await answer(True)
    assert [c[2] for c in fake.calls] == [SEND_HI]


async def test_once_connected_the_same_request_pauses_for_approval_with_the_new_account(fake, drive):
    del fake.accounts[(TEST_CTX["principal"], "mail")]
    turn, answer = drive(graph(call("mail_send", SEND_HI, "c1"), AIMessage(content="Mail has to be connected first."),
                               call("mail_send", SEND_HI, "c2"), AIMessage(content=DONE)))
    assert (await turn())[-1]["type"] == "done"

    fake.accounts[(TEST_CTX["principal"], "mail")] = ANA
    pause = paused(await turn("I connected Mail. Please continue."))

    assert pause["tool_calls"][0]["args"][ACCOUNT_ARG] == "ana@example.com" and fake.calls == []
    await answer(True)
    assert [c[1] for c in fake.calls] == ["MAIL_SEND"]


async def test_a_pause_from_before_the_refusal_was_recorded_says_none_connected_and_runs_nothing(fake, drive, monkeypatch):
    """A conversation paused by the version before this one, answered by this one."""
    del fake.accounts[(TEST_CTX["principal"], "mail")]

    async def older(ctx, calls):
        return {"app_accounts": {}}

    monkeypatch.setattr("app.agent.graph.build.make_resolver", lambda writes, tools: older)
    turn, answer = drive(graph(call("mail_send", SEND_HI, "c1"), AIMessage(content="Mail is not connected yet.")))

    pause = paused(await turn())
    await answer(True)

    assert pause["tool_calls"][0]["args"][ACCOUNT_ARG] == "none connected" and fake.calls == []


TEAMMATE = {**TEST_CTX, "principal": "a-teammate"}


@pytest.mark.parametrize("approved", [True, False], ids=["approve", "reject"])
async def test_the_worker_refuses_an_answer_by_anyone_but_the_accounts_owner_and_the_pause_stays(fake, drive, approved):
    """The API asked first, before the job was queued; the pause may be another one by now, so the worker's answer is the one that counts."""
    turn, answer = drive(graph(call("mail_send", SEND_HI, "c1"), AIMessage(content=DONE)))
    assert paused(await turn())["approvable_by"] == {"principal": TEST_CTX["principal"], "accounts": ["ana@example.com"]}

    refused = await answer(approved, TEAMMATE)

    assert [e["type"] for e in refused] == ["error"] and refused[0]["code"] == "approval_owner_only" and fake.calls == []
    assert (await answer(True))[-1]["type"] == "done" and len(fake.calls) == 1  # still waiting, for the owner


async def test_a_teammate_with_an_account_of_their_own_approves_a_call_on_the_teams(fake, drive):
    fake.accounts[(TEST_CTX["principal"], "mail")] = TEAM
    fake.accounts[(TEAMMATE["principal"], "mail")] = AccountRef("conn-mate", "mail", "personal", TEAMMATE["principal"], "mate@example.com")
    turn, answer = drive(graph(call("mail_send", SEND_HI, "c1"), AIMessage(content=DONE)))
    assert "approvable_by" not in paused(await turn())

    assert (await answer(True, TEAMMATE))[-1]["type"] == "done"

    assert fake.calls == [(TEAMMATE["principal"], "MAIL_SEND", SEND_HI, TEAM)]


async def test_a_read_runs_without_asking(fake, drive):
    turn, _ = drive(graph(call("mail_search", {"query": "invoice"}, "c1"), AIMessage(content="You have one invoice email from Bo.")))

    events = await turn()

    assert events[-1]["type"] == "done" and [c[1] for c in fake.calls] == ["MAIL_SEARCH"]
