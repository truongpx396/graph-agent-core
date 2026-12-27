"""The Slack bot: three tools (specs/038 data-model.md). It posts as itself, so it is the team's and never one person's.

It asks for public channels only. Everyone in the tenant acts through this one account, so a private channel the bot was invited to would be readable by
people Slack keeps out of it.
"""
from pydantic import Field

from connected_apps.catalog.fields import Args, prose, text
from connected_apps.catalog.slack import ConversationId, SendMessage, message_rows
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition


class ListChannels(Args):
    name: str | None = Field(max_length=100, description="Only those with this in their name. Null for all")


class ReadChannel(Args):
    channel_id: ConversationId = Field(description="As listed")
    max_messages: int | None = Field(ge=1, le=50, description="Null for 15")


READS = frozenset({"channels:read", "users:read"})

SLACKBOT = AppDefinition(
    id="slackbot", name="Slack bot", category="Communication", logo="slackbot.svg", tool_prefix="SLACKBOT_",
    description="Read the public channels your team's Slack bot was invited to, and post there as the bot once you approve.",
    method=OAuth2Method(provider="slack", scopes=(*sorted(READS), "channels:history", "chat:write")), scopes_allowed=frozenset({"team"}),
    tools=(
        ToolDefinition(
            "SLACKBOT_LIST_CHANNELS", "List channels", "Find the workspace's public Slack channels, and which of them the team's bot is in.", "read_only", ListChannels,
            READS,
        ),
        ToolDefinition(
            "SLACKBOT_READ_CHANNEL", "Read a channel", "Read the newest messages of a Slack channel the team's bot is in.", "read_only", ReadChannel,
            READS | {"channels:history"},
        ),
        ToolDefinition(
            "SLACKBOT_POST_MESSAGE", "Post as the bot", "Post in a Slack channel as the team's bot, only when the person asks for the bot.", "outward", SendMessage,
            READS | {"chat:write"}, idempotency="first_layer_only", rows=message_rows,
            describe=lambda args, account: f"Post in {text(args, 'channel_name')} in Slack, as the bot {account}: {prose(args, 'text')}",
        ),
    ),
)
