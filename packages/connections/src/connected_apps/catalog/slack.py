"""Slack, as the person: three tools (specs/038 data-model.md), and the arguments the Slack bot's share. What runs them is `providers/slack.py`.

A message goes out under the person's own name, so this app is connected for oneself only; `slackbot` is the team's.
"""
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StringConstraints

from connected_apps.catalog.fields import Args, Prose, moment, prose, rows, text
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

_CONVERSATION = re.compile(r"(?:.*/archives/)?([CDG][A-Z0-9]{6,20})(?:[/?#].*)?")


def _conversation_id(value: str) -> str:
    """Out of an id or a link. Slack also takes a channel's name or a person's id where it wants an id: neither can be checked against what the card says."""
    found = _CONVERSATION.fullmatch(value)
    if not found:
        raise ValueError("must be a conversation's id as listed (C…, G… or D…), or its link")
    return found[1]


ConversationId = Annotated[str, StringConstraints(max_length=500, strip_whitespace=True), AfterValidator(_conversation_id)]
MessageTime = Annotated[str, StringConstraints(max_length=17, strip_whitespace=True, pattern=r"^\d{10}\.\d{6}$")]


class SearchMessages(Args):
    query: str = Field(min_length=1, max_length=500, description="Words, and Slack's own filters: in:#general from:@bao after:2026-12-20")
    max_results: int | None = Field(ge=1, le=50, description="Null for 10")


class ListConversations(Args):
    kind: Literal["public", "private", "direct"] | None = Field(description="direct: messages with one person or a few. Null for all")
    name: str | None = Field(max_length=100, description="Only those with this in their name (a direct message has the person's). Null for all")


class SendMessage(Args):
    channel_id: ConversationId = Field(description="As listed")
    channel_name: str = Field(max_length=200, description="Its name as listed: the person approving sees it, and it is checked")
    text: Prose = Field(min_length=1, max_length=4_000, description="Plain text. An @name in it notifies nobody")
    thread_ts: MessageTime | None = Field(description="To reply in a thread: the number after `thread` beside the message. Null for a new message")


def _thread(args: Mapping[str, object]) -> str:
    """To the second, as Slack shows it over a message: two messages of one minute read the same on the card otherwise."""
    given = text(args, "thread_ts")
    try:
        return f"reply to the message of {moment(datetime.fromtimestamp(float(given), UTC), seconds=True)}" if given else ""
    except (ValueError, OverflowError, OSError):
        return given


def message_rows(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return rows(("To", text(args, "channel_name")), ("In a thread", _thread(args)), ("Message", prose(args, "text")))


READS = frozenset({"channels:read", "groups:read", "im:read", "mpim:read", "users:read"})

SLACK = AppDefinition(
    id="slack", name="Slack", category="Communication", logo="slack.svg", tool_prefix="SLACK_",
    description="Search your Slack messages and find your conversations, and send a message as you once you approve.",
    method=OAuth2Method(provider="slack", scopes=("search:read", *sorted(READS), "chat:write"), user_scopes=True), scopes_allowed=frozenset({"personal"}),
    tools=(
        ToolDefinition(
            "SLACK_SEARCH_MESSAGES", "Search messages", "Search the Slack messages the person can see, newest first.", "read_only", SearchMessages,
            frozenset({"search:read", "users:read"}),
        ),
        ToolDefinition(
            "SLACK_LIST_CHANNELS", "List channels", "Find the person's Slack channels and direct messages, with their ids.", "read_only", ListConversations, READS,
        ),
        ToolDefinition(
            "SLACK_SEND_MESSAGE", "Send a message", "Send a Slack message as the person, to a channel or a direct message found first.", "outward", SendMessage,
            READS | {"chat:write"}, idempotency="first_layer_only", rows=message_rows,
            describe=lambda args, account: f"Send to {text(args, 'channel_name')} in Slack, as {account}: {prose(args, 'text')}",
        ),
    ),
)
