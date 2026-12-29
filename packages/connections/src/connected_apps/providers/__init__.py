"""What each provider adds beyond OAuth itself: who the connected account is, how a pasted secret is checked, and what runs each tool.

Three registries, filled here from each provider's package (Google's is a package, the others are modules). A connect for an app with no `IDENTIFY`
entry is refused as `provider_error`, never stored half-known; a catalog tool with no runner is `provider_unavailable`, never a crash.
"""
from connected_apps.providers import facebook, google, notion, slack, telegram, x
from connected_apps.providers.types import (
    AccountInfo,
    CheckSecret,
    Identify,
    OutcomeUnknownError,
    SecretRefusedError,
    ToolRunner,
)

__all__ = [
    "CHECK_SECRET", "IDENTIFY", "MCP_RUNNERS", "TOOL_RUNNERS", "AccountInfo", "CheckSecret", "Identify", "OutcomeUnknownError", "SecretRefusedError", "ToolRunner",
]

# By app id: Slack and the Slack bot share a provider but read different tokens.
IDENTIFY: dict[str, Identify] = {**google.IDENTIFY, "notion": notion.identify, "slack": slack.identify_person, "slackbot": slack.identify_bot,
                                 "x": x.identify, "facebook": facebook.identify}
CHECK_SECRET: dict[str, CheckSecret] = {"telegram": telegram.check_token}  # by app id
TOOL_RUNNERS: dict[str, ToolRunner] = {**google.TOOL_RUNNERS, **notion.RUNNERS, **slack.RUNNERS, **telegram.RUNNERS, **x.RUNNERS, **facebook.RUNNERS}  # by Tool ID
MCP_RUNNERS = google.MCP_RUNNERS
