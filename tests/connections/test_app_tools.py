"""Connected-app tools as the agent calls them (specs/038 US3, T049): one per catalog tool, the account chosen by code, a write only on the
account recorded at its pause, exactly-once, and a timeout surfaced as a write that may have run."""
import asyncio
import dataclasses
import json

import pytest
from pydantic import BaseModel, Field

from app.core.tool_idempotency import MutatingToolTimedOutError
from app.core.tool_runtime import NO_CTX_REFUSAL
from app.core.untrusted import frame_untrusted
from app.domains.shared import app_tools
from app.domains.shared.policy import ActionAllowlistPolicy
from app.ports.outbound import idempotency
from app.ports.outbound.connected_apps import (
    ACCOUNT_ARG,
    APP_ACCOUNTS_KEY,
    METADATA_KEY,
    NO_ACCOUNT,
    AccountRef,
    Refusal,
    ToolSpec,
    connected_apps,
)
from tests.conftest import TEST_CTX
from tests.fakes.connected_apps import FakeConnectedApps
from tests.fakes.tool_call_ledger import InMemoryToolCallLedger


class Search(BaseModel):
    query: str = Field(max_length=100)


class Send(BaseModel):
    to: str = Field(max_length=200)
    subject: str = Field(max_length=200)


SEARCH = ToolSpec("MAIL_SEARCH", "mail_search", "mail", "Mail", "Search", "Search the mailbox.", "read_only", Search, None)
SEND = ToolSpec("MAIL_SEND", "mail_send", "mail", "Mail", "Send an email", "Send an email.", "outward", Send,
                lambda args, account: f"Send '{args['subject']}' to {args['to']} from {account}")
OTHER = ToolSpec("CHAT_POST", "chat_post", "chat", "Chat", "Post", "Post a message.", "outward", Search, lambda args, account: "Post")
POLICY = ActionAllowlistPolicy(frozenset({"mail_search", "mail_send"}))
ANA = AccountRef("conn-1", "mail", "personal", TEST_CTX["principal"], "ana@example.com")


@pytest.fixture
def fake():
    found = FakeConnectedApps([SEARCH, SEND, OTHER])
    found.accounts[(TEST_CTX["principal"], "mail")] = ANA
    with connected_apps.overriding(found), idempotency.tool_call_ledger.overriding(InMemoryToolCallLedger()):
        yield found


def tools(fake) -> dict:
    return {tool.name: tool for tool in app_tools.app_tools(["mail"], POLICY).tools}


def config(accounts: dict | None = None) -> dict:
    return {"configurable": {"ctx": TEST_CTX, "thread_id": "t-1", APP_ACCOUNTS_KEY: accounts or {}}}


async def call(tool, args: dict, *, call_id: str = "call-1", accounts: dict | None = None, cfg: dict | None = None):
    message = await tool.ainvoke({"name": tool.name, "args": args, "id": call_id, "type": "tool_call"}, config=cfg or config(accounts))
    return message.content


def test_each_spec_of_the_named_apps_is_a_tool_named_after_its_tool_id_with_the_catalogs_tier(fake):
    built = app_tools.app_tools(["mail"], POLICY)

    assert [t.name for t in built.tools] == ["mail_search", "mail_send"]
    assert built.capabilities == {"mail_search": "read_only", "mail_send": "outward"}
    assert all(t.metadata == {METADATA_KEY: "mail"} and app_tools.is_connected_app_tool(t) for t in built.tools)


def test_the_model_sees_the_catalogs_arguments_and_never_the_call_id_or_an_account(fake):
    schema = tools(fake)["mail_send"].tool_call_schema.model_json_schema()

    assert set(schema["properties"]) == {"to", "subject"} and schema["properties"]["to"]["maxLength"] == 200


def test_a_domain_naming_no_app_has_no_tools_and_asks_the_port_nothing():
    built = app_tools.app_tools([], POLICY)  # the port is unbound here: reading it would raise

    assert built.tools == [] and built.capabilities == {} and built.display == {}


async def test_a_read_uses_the_account_chosen_now(fake):
    assert await call(tools(fake)["mail_search"], {"query": "invoice"}) == "ran MAIL_SEARCH"
    assert fake.calls == [(TEST_CTX["principal"], "MAIL_SEARCH", {"query": "invoice"}, ANA)]


async def test_a_read_with_no_account_returns_the_refusal_object(fake):
    del fake.accounts[(TEST_CTX["principal"], "mail")]

    result = json.loads(await call(tools(fake)["mail_search"], {"query": "invoice"}))

    assert result["connected_apps_refusal"]["kind"] == "not_connected" and fake.calls == []


async def test_a_write_runs_on_the_account_recorded_at_its_pause(fake):
    recorded = AccountRef("conn-team", "mail", "team", None, "team@example.com")
    fake.accounts[(TEST_CTX["principal"], "mail")] = recorded

    await call(tools(fake)["mail_send"], {"to": "bo@example.com", "subject": "Hi"}, accounts={"call-1": recorded.as_record()})

    assert fake.calls[0][3] == recorded


async def test_a_write_nobody_was_shown_an_account_for_is_refused_and_runs_nothing(fake):
    result = json.loads(await call(tools(fake)["mail_send"], {"to": "bo@example.com", "subject": "Hi"}))

    assert result["connected_apps_refusal"]["kind"] == "account_changed" and fake.calls == []


async def test_a_write_with_no_account_now_and_none_recorded_says_not_connected(fake):
    del fake.accounts[(TEST_CTX["principal"], "mail")]

    result = json.loads(await call(tools(fake)["mail_send"], {"to": "bo@example.com", "subject": "Hi"}))

    assert result["connected_apps_refusal"]["kind"] == "not_connected"


async def test_a_refusal_from_the_run_is_the_refusal_object(fake):
    fake.answers["MAIL_SEND"] = Refusal("account_changed", "mail", "Mail", "The Mail account changed.")

    result = json.loads(await call(tools(fake)["mail_send"], {"to": "bo@example.com", "subject": "Hi"}, accounts={"call-1": ANA.as_record()}))

    assert result == {"connected_apps_refusal": {"kind": "account_changed", "app": "mail", "app_name": "Mail", "message": "The Mail account changed."}}


async def test_a_replayed_write_does_not_reach_the_provider_again(fake):
    send, args, accounts = tools(fake)["mail_send"], {"to": "bo@example.com", "subject": "Hi"}, {"call-1": ANA.as_record()}

    first = await call(send, args, accounts=accounts)
    again = await call(send, args, accounts=accounts)

    assert first == again == "ran MAIL_SEND" and len(fake.calls) == 1
    assert fake.call_ids == ["call-1"]  # what the package marks the email with, for a delivery this layer did not see


async def test_a_write_that_times_out_is_surfaced_as_one_that_may_have_run(fake, monkeypatch):
    monkeypatch.setattr("app.core.tool_runtime.TOOL_TIMEOUT_SECONDS", 0.01)

    async def slow(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(fake, "run", slow)
    send = tools(fake)["mail_send"]

    with pytest.raises(MutatingToolTimedOutError):
        await send.coroutine(config(accounts={"call-1": ANA.as_record()}), "call-1", to="bo@example.com", subject="Hi")


async def test_a_tool_that_carries_files_is_waited_for_longer_than_the_rest(fake, monkeypatch):
    monkeypatch.setattr("app.core.tool_runtime.TOOL_TIMEOUT_SECONDS", 0.01)
    real, accounts = fake.run, {"call-1": ANA.as_record(), "call-2": ANA.as_record()}

    async def slow(*args, **kwargs):
        await asyncio.sleep(0.05)
        return await real(*args, **kwargs)

    monkeypatch.setattr(fake, "run", slow)

    with pytest.raises(MutatingToolTimedOutError):
        await call(tools(fake)["mail_send"], {"to": "a", "subject": "b"}, accounts=accounts)
    fake.specs[1] = dataclasses.replace(SEND, timeout_seconds=5)
    assert "ran MAIL_SEND" in await call(tools(fake)["mail_send"], {"to": "a", "subject": "c"}, accounts=accounts, call_id="call-2")


async def test_a_tool_the_domains_policy_does_not_list_is_refused(fake):
    send = {t.name: t for t in app_tools.app_tools(["mail"], ActionAllowlistPolicy(frozenset({"mail_search"}))).tools}["mail_send"]

    assert await call(send, {"to": "a", "subject": "b"}, accounts={"call-1": ANA.as_record()}) == NO_CTX_REFUSAL and fake.calls == []


@pytest.mark.parametrize("name", ["mail_search", "mail_send"])
async def test_no_context_refuses_before_the_port(fake, name):
    assert await call(tools(fake)[name], {"query": "x"} if name == "mail_search" else {"to": "a", "subject": "b"}, cfg={"configurable": {}}) == NO_CTX_REFUSAL
    assert fake.calls == []


def test_the_card_names_the_account_shown_and_reads_the_catalogs_sentence(fake):
    display = app_tools.app_tools(["mail"], POLICY).display

    effect = display["mail_send"].describe({"to": "bo@example.com", "subject": "Hi", ACCOUNT_ARG: "ana@example.com"})

    assert effect.text == "Send 'Hi' to bo@example.com from ana@example.com" and ("Account", "ana@example.com") in effect.fields
    assert display["mail_send"].label == "Send an email" and display["mail_search"].describe is None


def test_a_card_with_no_account_found_says_so(fake):
    effect = app_tools.app_tools(["mail"], POLICY).display["mail_send"].describe({"to": "bo@example.com", "subject": "Hi"})

    assert ("Account", NO_ACCOUNT) in effect.fields


def _step(name, **words):
    return app_tools._display(ToolSpec("MAIL_SEARCH", name, "mail", "Mail", "Search", "Search the mailbox.", "read_only", Search, None, **words))


def test_a_steps_row_says_what_the_catalog_says_of_the_call_and_of_its_unframed_result():
    """"Search files" five times over, with nothing else, told a person nothing about what the agent was doing."""
    display = _step("mail_search", subject=lambda args: f"Mail · {args['query']}", summarize=lambda result: result.upper())

    assert display.subject({"query": "rent"}) == "Mail · rent"
    assert display.summarize(frame_untrusted("two emails")) == "TWO EMAILS"


@pytest.mark.parametrize("words", [{}, {"summarize": lambda result: "3 emails"}], ids=["no words of its own", "with words"])
def test_a_call_that_did_not_run_says_why_on_its_row(words):
    """It is no error to the graph, so its step looked like one that had worked."""
    refused = Refusal("provider_unavailable", "mail", "Mail", "Mail did not answer, so nothing was done.")

    assert _step("mail_search", **words).summarize(app_tools._text(refused)) == "Mail did not answer, so nothing was done."
