"""A contract test over EVERY non-read-only tool of EVERY domain plugin. Principles II and IV (mandatory
approval; exactly-once side effects) are non-negotiable, and a write tool is safe only if it remembers three
things: refuse without a valid tenant/principal context, route its real work through `idempotent()`, and hand
`idempotent()` the injected `tool_call_id` and its own name. Per-behavior tests existed, but nothing failed if
a NEW write tool, or an edit, dropped one of the three. This does.

It enumerates tools from the registry, not a list kept here, so a tool is covered the moment it is registered,
and because its sample arguments must be declared below, adding one forces its author to read the checklist
(`.claude/rules/side-effect-tools.md`).

It does NOT prove `idempotent()` is exactly-once (tests/core/test_tool_idempotency.py) or that a tool's
row-level uniqueness holds at the store (the per-store tests); it pins that every write tool is *wired* to
them.
"""
import sys

import pytest

from app.domains.registry import DOMAINS
from app.ports.outbound.connected_apps import APP_ACCOUNTS_KEY, AccountRef
from tests.conftest import TEST_CTX

# Valid arguments for each write tool — exactly what the model would pass, minus
# the injected `tool_call_id`. A tool missing from this table fails
# `test_every_write_tool_has_sample_arguments` with instructions.
SAMPLE_ARGS: dict[str, dict] = {
    "add_note": {"title": "Refunds", "content": "30 days.", "topic": "company"},
    "remember": {"content": "prefers email"},
    "create_ticket": {"subject": "Login broken", "description": "Cannot sign in."},
    "open_ticket": {"subject": "Billing: charged twice", "description": "My card was charged twice for one order."},
    "add_ticket_comment": {"ticket_id": 1, "comment": "Any update?"},
    "escalate_to_human": {"ticket_id": 1, "reason": "angry customer"},
    "fetch_external_reference": {"url": "https://example.com/status"},
    "log_incident": {"summary": "Checkpoint errors rising"},
    "resolve_incident": {"incident_id": 1, "resolution": "restarted the worker"},
    "post_to_team_channel": {"channel": "ops-alerts", "message": "Queue is backing up"},
    "check_vendor_status_page": {"url": "https://status.example.com"},
    "web_search": {"query": "Stripe API status page"},
    "log_lead_interaction": {"name": "Ada", "contact": "ada@example.com", "notes": "asked for pricing"},
    "schedule_followup": {"contact": "ada@example.com", "due_in_days": 3, "note": "send the quote"},
    "handoff_to_human": {"contact": "ada@example.com", "brief_summary": "wants a demo", "reason": "pricing"},
    "mark_lead_lost": {"contact": "ada@example.com", "reason": "went with a competitor"},
    "enrich_lead_from_website": {"contact": "ada@example.com", "url": "https://example.com"},
    "read_vendor_page": {"url": "https://umbrella-logistics.example/contact"},
    "prepare_payment_run": {"invoice_ids": ["ERP-110"], "due_by": None},
    "hold_payment": {"invoice_id": "ERP-115", "reason": "likely_duplicate"},
    "release_hold": {"invoice_id": "ERP-115", "why": "the vendor confirmed by phone that it is a different invoice"},
    "record_callback": {"mail_id": "VB-1", "phone": "555-0100", "outcome": "confirmed", "note": "the vendor said it asked for the change"},
    "gmail_create_draft": {"to": ["bao@example.com"], "subject": "Lunch", "body": "At noon?"},
    "gmail_send_email": {"to": ["bao@example.com"], "subject": "Lunch", "body": "At noon?"},
    "gmail_reply_to_thread": {"message_id": "m1", "to": ["bao@example.com"], "body": "Agreed."},
    "gmail_add_label": {"message_id": "m1", "subject": "Invoice 7", "label": "To pay"},
    "gcal_create_event": {"title": "Call", "start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00"},
    "gcal_update_event": {"event_id": "e1", "current_title": "Call", "location": "Room 2"},
    "gcal_cancel_event": {"event_id": "e1", "title": "Call"},
    "gdrive_create_folder": {"name": "2027"},
    "gdrive_create_text_file": {"name": "notes.txt", "content": "Hello"},
    "gdrive_share_file": {"file_id": "f1", "name": "Notes", "email": "bao@example.com", "role": "reader"},
    "gsheets_create_spreadsheet": {"title": "Money"},
    "gsheets_append_rows": {"spreadsheet_id": "s1", "title": "Money", "range": "Budget", "rows": [["Rent", "1200"]]},
    "gsheets_update_range": {"spreadsheet_id": "s1", "title": "Money", "range": "Budget!B2", "rows": [["1300"]]},
    "gdocs_create_document": {"title": "Plan", "content": "Hello"},
    "gdocs_append_text": {"document_id": "d1", "title": "Plan", "text": "Next"},
    "notion_create_page": {"parent_id": "1429989f-e8ac-4eff-bc8f-57f56486db54", "parent_title": "Plans", "title": "Notes", "content": "Hello"},
    "notion_append_to_page": {"page_id": "1429989f-e8ac-4eff-bc8f-57f56486db54", "title": "Plan", "content": "Next"},
    "slack_send_message": {"channel_id": "C0GENERAL1", "channel_name": "#general", "text": "Hello"},
    "slackbot_post_message": {"channel_id": "C0GENERAL1", "channel_name": "#general", "text": "Hello"},
    "telegram_send_message": {"chat_id": "42", "chat_name": "Bao Tran (@bao)", "text": "Hello"},
    "fb_publish_page_post": {"message": "Hello", "link": None},
    "fb_publish_page_photos": {"message": "Hello", "pictures": [{"file_id": "d1", "name": "shop.png"}]},
    "fb_publish_page_video": {"message": "Hello", "video": {"file_id": "d1", "name": "shop.mp4"}},
    "fb_reply_to_comment": {"comment_id": "10_20", "comment": "Are you open?", "message": "Yes"},
    "run_command_in_sandbox": {"command": "echo hi"},
    "run_python_in_sandbox": {"script": "print('hi')"},
    "read_sandbox_file": {"path": "/workspace/out.txt"},
    "write_sandbox_file": {"path": "/workspace/out.txt", "content": "hi"},
}

# A connected-app write runs only on the account its approval recorded (specs/038 US3); the other tools ignore this.
APPROVED = {"call-contract-1": AccountRef("conn-1", "any", "personal", TEST_CTX["principal"], "ana@example.com").as_record()}


def _write_tools() -> list[tuple[str, object]]:
    """(`<domain>:<tool>`, tool) for every tool that is not `read_only`. A tool
    a plugin leaves out of its capability mapping counts as `outward` — the
    same default `graph_edge_route_after_agent` applies — so it is in scope too."""
    found = []
    for domain, (_manifest, plugin) in sorted(DOMAINS.items()):
        capabilities = plugin.tool_capabilities()
        for tool in plugin.tools():
            if capabilities.get(tool.name, "outward") != "read_only":
                found.append((f"{domain}:{tool.name}", tool))
    return found


WRITE_TOOLS = _write_tools()
IDS = [tool_id for tool_id, _ in WRITE_TOOLS]


def _call(tool, config):
    """Invoked the way ToolNode does — as a tool call, so the injected
    `tool_call_id` is filled in and the args are validated by the schema."""
    return tool.ainvoke(
        {"name": tool.name, "args": SAMPLE_ARGS[tool.name], "id": "call-contract-1", "type": "tool_call"},
        config=config,
    )


@pytest.fixture
def spies(monkeypatch):
    """Replaces `idempotent` and `arun_with_timeout` in every module that
    defines a write tool: the first records how it was called, the second fails
    the test if a tool reaches its real work without going through the first."""
    idempotent_calls: list[dict] = []

    async def spy_idempotent(*, tool_call_id, ctx, config, tool_name, fn):
        idempotent_calls.append({"tool_call_id": tool_call_id, "tool_name": tool_name, "ctx": ctx})
        return "CANNED-RESULT"

    async def forbidden(*args, **kwargs):
        raise AssertionError("a write tool reached its real work without going through idempotent()")

    for module_name in {tool.coroutine.__module__ for _id, tool in WRITE_TOOLS}:
        module = sys.modules[module_name]
        monkeypatch.setattr(module, "idempotent", spy_idempotent, raising=False)
        monkeypatch.setattr(module, "arun_with_timeout", forbidden, raising=False)
    return idempotent_calls


def test_the_inventory_found_the_write_tools():
    """Guards the enumeration itself: if a refactor made `_write_tools()` come
    back empty, every test below would pass vacuously."""
    names = {tool_id.split(":", 1)[1] for tool_id in IDS}
    assert {"add_note", "create_ticket", "log_incident", "log_lead_interaction", "run_command_in_sandbox"} <= names
    assert len(WRITE_TOOLS) >= 20


def test_every_write_tool_has_sample_arguments():
    missing = sorted({tool_id.split(":", 1)[1] for tool_id in IDS} - SAMPLE_ARGS.keys())
    assert not missing, (
        f"New write tool(s) {missing}: add valid sample arguments to SAMPLE_ARGS in this file, and confirm each "
        "satisfies the checklist in .claude/rules/side-effect-tools.md (capability tier, ctx check, idempotent(), "
        "row-level uniqueness, tenant-scoped SQL, tests)."
    )


@pytest.mark.parametrize("tool_id,tool", WRITE_TOOLS, ids=IDS)
async def test_a_write_tool_refuses_without_a_valid_context_and_does_nothing(spies, tool_id, tool):
    """No ctx means the request never had a security context stamped upstream
    (Principle I) — the tool must refuse BEFORE idempotent() or any store."""
    result = await _call(tool, {"configurable": {}})

    assert "Refused" in str(result.content), f"{tool_id} did not refuse: {result.content!r}"
    assert spies == [], f"{tool_id} reached idempotent() without a valid ctx"


@pytest.mark.parametrize("tool_id,tool", WRITE_TOOLS, ids=IDS)
async def test_a_write_tool_runs_its_work_through_idempotent_with_its_call_id_and_name(spies, tool_id, tool):
    """Principle IV layer one: with a valid ctx the work goes through
    `idempotent()`, keyed by the injected call id and the tool's own name — the
    key a replayed call is recognized by."""
    await _call(tool, {"configurable": {"ctx": TEST_CTX, "thread_id": "contract-thread", APP_ACCOUNTS_KEY: APPROVED}})

    assert len(spies) == 1, f"{tool_id} called idempotent() {len(spies)} times, expected exactly once"
    assert spies[0]["tool_call_id"] == "call-contract-1"
    assert spies[0]["tool_name"] == tool.name
    assert spies[0]["ctx"]["tenant"] == TEST_CTX["tenant"]
