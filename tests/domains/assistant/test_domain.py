"""The personal assistant (app/domains/assistant): exactly the catalog's tools for its apps, in the catalog's tiers, and none that runs on its own."""
import json

import pytest

from app.agent.graph import tool_display
from app.connections_integration.adapter import PackageConnectedApps
from app.domains.assistant.domain import (
    APPS,
    ASSISTANT_DOMAIN_PLUGIN,
    ASSISTANT_MANIFEST,
    ASSISTANT_POLICY,
)
from app.domains.registry import DOMAINS
from app.ports.outbound.connected_apps import ACCOUNT_ARG, connected_apps
from connected_apps.catalog import registry
from tests.connections.memory_world import configure

TIERS = {
    "gmail_search_messages": "read_only", "gmail_get_message": "read_only", "gmail_create_draft": "mutating", "gmail_send_email": "outward",
    "gmail_reply_to_thread": "outward", "gmail_add_label": "mutating",
    "gcal_list_events": "read_only", "gcal_find_free_time": "read_only", "gcal_create_event": "outward", "gcal_update_event": "outward",
    "gcal_cancel_event": "outward",
    "gdrive_search_files": "read_only", "gdrive_get_file_text": "read_only", "gdrive_create_folder": "mutating", "gdrive_create_text_file": "mutating",
    "gdrive_share_file": "outward",
    "gsheets_get_values": "read_only", "gsheets_create_spreadsheet": "mutating", "gsheets_append_rows": "mutating", "gsheets_update_range": "mutating",
    "gdocs_get_text": "read_only", "gdocs_create_document": "mutating", "gdocs_append_text": "mutating",
    "notion_search": "read_only", "notion_get_page": "read_only", "notion_query_database": "read_only", "notion_create_page": "mutating",
    "notion_append_to_page": "mutating",
    "slack_search_messages": "read_only", "slack_list_channels": "read_only", "slack_send_message": "outward",
    "slackbot_list_channels": "read_only", "slackbot_read_channel": "read_only", "slackbot_post_message": "outward",
    "telegram_get_bot": "read_only", "telegram_get_chat": "read_only", "telegram_send_message": "outward",
    "x_get_my_posts": "read_only", "x_get_mentions": "read_only", "x_create_post": "outward", "x_reply_to_post": "outward",
    "fb_list_page_posts": "read_only", "fb_publish_page_post": "outward", "fb_reply_to_comment": "outward", "ask_clarification": "read_only",
}  # fmt: skip


def test_its_tools_and_their_tiers_are_these():
    """A golden list: a tool the package gains, or a tier that drops to one that runs without a person, is an edit made here on purpose."""
    capabilities = ASSISTANT_DOMAIN_PLUGIN.tool_capabilities()

    assert {tool.name: capabilities[tool.name] for tool in ASSISTANT_DOMAIN_PLUGIN.tools()} == TIERS


def test_its_policy_permits_the_apps_tools_and_no_other():
    """A tool the policy does not list is offered to the model and then refused every time."""
    assert ASSISTANT_POLICY.actions == {spec.name for spec in PackageConnectedApps(every_app=True).tool_specs(APPS)}


def test_nothing_runs_without_a_person_and_no_document_is_searched_first():
    assert ASSISTANT_MANIFEST.auto_approvable == () and ASSISTANT_MANIFEST.prefetch == "never" and ASSISTANT_MANIFEST.audience == "staff"


def test_no_answer_is_replayed_since_a_mailbox_or_a_page_changes_between_two_questions():
    assert ASSISTANT_MANIFEST.cache_answers is False


def test_with_no_app_configured_it_can_only_ask(monkeypatch):
    real_apps = registry._APPS
    configure(monkeypatch, connected_apps_enabled="")  # not this machine's `.env`, which may configure them
    monkeypatch.setattr(registry, "_APPS", real_apps)
    with connected_apps.overriding(PackageConnectedApps()):
        assert [tool.name for tool in ASSISTANT_DOMAIN_PLUGIN.tools()] == ["ask_clarification"]


def test_no_other_domain_has_a_connected_apps_tool():
    assert {name for name, (_, plugin) in DOMAINS.items() if {tool.name for tool in plugin.tools()} & (TIERS.keys() - {"ask_clarification"})} == {"assistant"}


def card(name: str, **args) -> dict:
    [item] = tool_display.approval_items(
        [{"id": "c1", "name": name, "args": args | {ACCOUNT_ARG: "ana@example.com"}}], ASSISTANT_DOMAIN_PLUGIN.tool_capabilities(),
        ASSISTANT_DOMAIN_PLUGIN.tool_display())
    return {row["label"]: row["value"] for row in item["fields"]}


def test_the_card_shows_whose_account_who_gets_it_and_what_it_says():
    """The web card lays out the rows and not the sentence, so before the rows existed it showed the account alone."""
    assert card("gmail_send_email", to=["bao@example.com"], cc=["lan@example.com"], subject="Lunch", body="Hi Bao,\n\nAt noon?") == {
        "Account": "ana@example.com", "To": "bao@example.com", "Cc": "lan@example.com", "Subject": "Lunch", "Message": "Hi Bao,\nAt noon?"}


def test_the_card_of_new_rows_shows_the_cells():
    """The rows are a list of lists, which the host's own card lines have no words for: the catalog lays them out."""
    assert card("gsheets_append_rows", spreadsheet_id="s1", title="Money", range="December", rows=[["Rent", "1200"], ["Power", "300"]]) == {
        "Account": "ana@example.com", "Spreadsheet": "Money", "Below": "December", "New rows": "2 rows:\nRent | 1200\nPower | 300"}


def test_a_message_too_long_for_the_card_says_how_much_is_missing():
    shown = card("gmail_send_email", to=["bao@example.com"], subject="s", body="x" * 5_000)["Message"]

    assert shown.endswith("[4,201 more characters are not shown here]") and shown.startswith("x" * 799 + "…")


@pytest.mark.parametrize("args", [{"cc": None, "subject": "s"}, {"subject": "s"}, {"cc": "null", "subject": "s"}])
def test_the_ways_a_model_says_nothing_are_accepted(args):
    send = next(tool for tool in ASSISTANT_DOMAIN_PLUGIN.tools() if tool.name == "gmail_send_email")

    parsed = send.args_schema.model_validate({"to": ["bao@example.com"], "body": "b", "tool_call_id": "c1", **args})

    assert parsed.cc is None


def test_what_the_model_is_sent_is_small_enough_and_plain_json():
    from langchain_core.utils.function_calling import convert_to_openai_tool

    schemas = [convert_to_openai_tool(tool) for tool in ASSISTANT_DOMAIN_PLUGIN.tools()]

    # Measured 2026-12-28: 29,892 characters for these 45 (finance sends 20,467 for 21), and the hosted model chose among them nearly as well as among 29. Another app is a
    # choice to make on a model's answers (`scripts/checks/prompt_behaviour.py --domain assistant`), not by raising this (specs/038 research.md R10).
    assert len(json.dumps(schemas)) < 30_500 and all("tool_call_id" not in json.dumps(one) for one in schemas)
