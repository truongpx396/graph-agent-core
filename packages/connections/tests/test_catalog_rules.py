"""The catalog's rules (catalog/checks.py), over a fake two-app catalog that follows them and over each way to break one, and over the real
registry, so an app cannot be added that breaks a rule (specs/038 data-model.md; constitution Principle III)."""
import dataclasses
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, Field, StringConstraints

from connected_apps import catalog
from connected_apps.catalog import (
    AppDefinition,
    OAuth2Method,
    SecretMethod,
    Source,
    ToolDefinition,
    catalog_problems,
)

Email = Annotated[str, StringConstraints(max_length=320)]


class SearchArgs(BaseModel):
    query: str = Field(max_length=500)
    max_results: int = Field(default=10, ge=1, le=25)


class SendArgs(BaseModel):
    to: list[Email] = Field(max_length=20)
    subject: str = Field(max_length=300)
    body: str = Field(max_length=20_000)
    reply_to: str | None = Field(default=None, max_length=200)


class ChatArgs(BaseModel):
    chat_id: str = Field(max_length=64)
    text: str = Field(max_length=4096)
    silent: bool = False
    kind: Literal["text", "markdown"] = "text"


def _describe(args, account):
    return f"Send as {account}"


MAIL = AppDefinition(
    id="mail", name="Mail", category="Communication", description="A mailbox.", logo="mail.svg", tool_prefix="MAIL_",
    method=OAuth2Method(provider="google", scopes=("mail.read", "mail.send")), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition("MAIL_SEARCH", "Search", "Search the mailbox.", "read_only", SearchArgs, frozenset({"mail.read"})),
        ToolDefinition("MAIL_SEND", "Send", "Send an email.", "outward", SendArgs, frozenset({"mail.send"}), _describe, "natural"),
    ),
)
CHAT = AppDefinition(
    id="chat", name="Chat", category="Communication", description="A bot.", logo="chat.svg", tool_prefix="CHAT_",
    method=SecretMethod(field_label="Bot token", help="Ask the bot's maker."), scopes_allowed=frozenset({"team"}),
    tools=(ToolDefinition("CHAT_SEND", "Send", "Send a message.", "outward", ChatArgs, frozenset(), _describe, "first_layer_only"),),
)


def _with_tool(app: AppDefinition, index: int, **changes) -> AppDefinition:
    tools = list(app.tools)
    tools[index] = dataclasses.replace(tools[index], **changes)
    return dataclasses.replace(app, tools=tuple(tools))


def test_a_catalog_that_follows_the_rules_has_no_problems():
    assert catalog_problems([MAIL, CHAT]) == []


def test_the_real_catalog_follows_the_rules():
    assert catalog_problems(catalog.all_apps()) == []


class Unbounded(BaseModel):
    text: str


class UnboundedOptional(BaseModel):
    text: str | None = None


class UnboundedList(BaseModel):
    to: list[Email]


class UnboundedItems(BaseModel):
    to: list[str] = Field(max_length=5)


class FreeForm(BaseModel):
    extra: dict[str, str] = Field(default_factory=dict)


class Anything(BaseModel):
    value: Any = None


class Nested(BaseModel):
    inner: Unbounded


@pytest.mark.parametrize(
    ("broken", "expected"),
    [
        ([MAIL, dataclasses.replace(CHAT, id="mail")], "app id 'mail' is used twice"),
        ([MAIL, _with_tool(CHAT, 0, tool_id="MAIL_SEARCH")], "Tool ID MAIL_SEARCH is used twice"),
        ([dataclasses.replace(MAIL, id="Mail")], "app id 'Mail'"),
        ([dataclasses.replace(MAIL, category="Games")], "category 'Games'"),
        ([dataclasses.replace(MAIL, scopes_allowed=frozenset())], "scopes_allowed"),
        ([dataclasses.replace(MAIL, scopes_allowed=frozenset({"everyone"}))], "scopes_allowed"),
        ([dataclasses.replace(MAIL, tool_prefix="mail_")], "tool_prefix"),
        ([_with_tool(MAIL, 0, tool_id="mail_search")], "a Tool ID must match"),
        ([_with_tool(MAIL, 0, tool_id="MX")], "a Tool ID must match"),
        ([_with_tool(MAIL, 0, tool_id="CHAT_SEARCH")], "does not start with mail's prefix MAIL_"),
        ([_with_tool(MAIL, 1, describe=None)], "a write needs `describe`"),
        ([_with_tool(MAIL, 1, idempotency=None)], "a write needs an `idempotency`"),
        ([_with_tool(MAIL, 1, idempotency="hope")], "a write needs an `idempotency`"),
        ([_with_tool(MAIL, 0, tier="mutating")], "a write needs `describe`"),
        ([_with_tool(MAIL, 0, needs_scopes=frozenset({"drive"}))], "never asks for them"),
        ([_with_tool(CHAT, 0, needs_scopes=frozenset({"chat.write"}))], "a secret grants no scopes"),
        ([_with_tool(MAIL, 1, source=Source("files", frozenset()))], "reads from 'files', which is not an app here"),
        ([MAIL, _with_tool(CHAT, 0, source=Source("mail", frozenset({"mail.delete"})))], "CHAT_SEND: reads from 'mail'"),
        ([_with_tool(MAIL, 0, args=Unbounded)], "MAIL_SEARCH.args.text is a string with no max_length"),
        ([_with_tool(MAIL, 0, args=UnboundedOptional)], "MAIL_SEARCH.args.text is a string with no max_length"),
        ([_with_tool(MAIL, 0, args=UnboundedList)], "MAIL_SEARCH.args.to is a list with no max_length"),
        ([_with_tool(MAIL, 0, args=UnboundedItems)], "MAIL_SEARCH.args.to[] is a string with no max_length"),
        ([_with_tool(MAIL, 0, args=FreeForm)], "MAIL_SEARCH.args.extra is a free-form mapping"),
        ([_with_tool(MAIL, 0, args=Anything)], "MAIL_SEARCH.args.value is Any"),
        ([_with_tool(MAIL, 0, args=Nested)], "MAIL_SEARCH.args.inner.text is a string with no max_length"),
    ],
)
def test_each_broken_rule_is_named(broken, expected):
    problems = catalog_problems(broken)

    assert any(expected in problem for problem in problems), problems
