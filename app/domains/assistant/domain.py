"""The personal assistant: the domain that acts through the accounts a person connected (specs/038; docs/TOOL_PATTERNS.md 206).

It has no store and no tool of its own. Its tools are the catalog's, for the apps in `APPS` that the deployment has configured, made in one place
(`app/domains/shared/app_tools.py`): a read runs, and every write waits for the person, on a card that names the account. With no app configured it
can only say so, so a deployment that does not use connected apps leaves it out of `ENABLED_DOMAINS`.

Three choices in the manifest. No answer is replayed (`cache_answers`): what it reads changes between two questions. No document search before each turn (`prefetch="never"`): it answers from the person's own accounts, not from the company's
pages. And `allowed_tools` stays empty, which exposes all of them: which apps are configured is read when a graph is built, not when this is imported.
"""
from dataclasses import dataclass
from pathlib import Path

from langchain_core.tools import BaseTool

from app.agent.tools.builtin import SHARED_TOOL_CAPABILITIES, ask_clarification
from app.agent.tools.display import SHARED_TOOL_DISPLAY
from app.agent.tools.prompt_files import load_prompt
from app.core.security import Policy
from app.domains.shared.app_tools import AppTools, app_tools
from app.domains.shared.policy import ActionAllowlistPolicy
from app.ports.outbound.domains import AgentManifest, DomainPlugin, ToolDisplay

# Each provider's pull request adds its app here and its tools below. An app the deployment has not configured contributes no tool.
APPS = ("gmail", "googlecalendar", "googledrive", "googlesheets", "googledocs", "notion", "slack", "slackbot", "telegram", "x", "facebook")

# Named one by one, not read from the catalog: a tool the package gains is one this assistant may not use until somebody decides it may.
ASSISTANT_POLICY = ActionAllowlistPolicy(
    frozenset(
        {
            "gmail_search_messages", "gmail_get_message", "gmail_create_draft", "gmail_send_email", "gmail_reply_to_thread", "gmail_add_label",
            "gcal_list_events", "gcal_find_free_time", "gcal_create_event", "gcal_update_event", "gcal_cancel_event",
            "gdrive_search_files", "gdrive_get_file_text", "gdrive_create_folder", "gdrive_create_text_file", "gdrive_share_file",
            "gsheets_get_values", "gsheets_create_spreadsheet", "gsheets_append_rows", "gsheets_update_range",
            "gdocs_get_text", "gdocs_create_document", "gdocs_append_text",
            "notion_search", "notion_get_page", "notion_query_database", "notion_create_page", "notion_append_to_page",
            "slack_search_messages", "slack_list_channels", "slack_send_message",
            "slackbot_list_channels", "slackbot_read_channel", "slackbot_post_message",
            "telegram_get_bot", "telegram_get_chat", "telegram_send_message",
            "x_get_my_posts", "x_get_mentions", "x_create_post", "x_reply_to_post",
            "fb_list_page_posts", "fb_publish_page_post", "fb_reply_to_comment",
        }
    )
)


def _apps() -> AppTools:
    return app_tools(APPS, ASSISTANT_POLICY)


@dataclass
class _AssistantDomainPlugin:
    def tools(self) -> list[BaseTool]:
        return [*_apps().tools, ask_clarification]

    def tool_capabilities(self) -> dict[str, str]:
        return {**_apps().capabilities, "ask_clarification": SHARED_TOOL_CAPABILITIES["ask_clarification"]}

    def tool_display(self) -> dict[str, ToolDisplay]:
        return {**SHARED_TOOL_DISPLAY, **_apps().display}

    def policy(self) -> Policy:
        return ASSISTANT_POLICY


ASSISTANT_DOMAIN_PLUGIN: DomainPlugin = _AssistantDomainPlugin()

ASSISTANT_MANIFEST = AgentManifest(
    name="assistant",
    system_prompt=load_prompt(Path(__file__).with_name("prompt.md")),
    # Nothing here may ever run without a person: each write acts as them (constitution Principle II; `build_graph` refuses it too).
    auto_approvable=(),
    display_name="Personal Assistant",
    description=(
        "Works in the accounts you connect on the Apps page: finds and reads your email, calendar, files, documents, notes and Slack messages, writes through your Telegram bot, reads your posts on X and on your "
        "Facebook Page, and sends, books, posts, writes and shares once you approve. Every change waits for you."
    ),
    icon="user",
    suggest_followups=False,
    prefetch="never",
    # "What are my last three emails?" asked again is a new question: the cache answered it from an hour ago, and still did after a reconnect (pattern 212).
    cache_answers=False,
)
