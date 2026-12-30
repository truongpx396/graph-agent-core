"""Runs in the DEFAULT suite (no marker, no model, no Docker): what the DeepEval tier relies on and a nightly run would find too late.

The suite ran with no backend behind its tools: each returned an error, the model wrote an answer anyway and the case passed. So every tool of
every domain must work against `world.py` (a new tool or port without a fake fails here), and the eval gateway must have no way to let another
model answer for the one under test.
"""
import pytest
import yaml
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from app.agent.tools import run_subagent
from app.core.config import settings
from app.domains.registry import DOMAINS
from app.domains.shared.mail_tools import TEAM_ONLY
from tests.deepeval.gateway import DEV_CONFIG, eval_config
from tests.deepeval.harness import Conversation, HarnessError, Target, Turn
from tests.deepeval.world import World
from tests.fakes.conformance import mismatches

_URL = "https://example.com"
_JANE = "jane@acme.com"
_ARGS: dict[str, dict] = {
    "skill_search": {"query": "a task"},
    "search_docs": {"query": "support hours", "topic": None, "doc_ids": None},
    "calculator": {"expression": "2 + 2"},
    "add_note": {"title": "t", "content": "c", "topic": "company"},
    "remember": {"content": "likes short answers"},
    "query_employees": {"department": "Sales", "name_contains": None},
    "ask_clarification": {"question": "Which one?", "options": ["a", "b"]},
    "create_ticket": {"subject": "s", "description": "d", "priority": "normal", "escalation_reason": "refund"},
    "open_ticket": {"subject": "s", "description": "d"},
    "check_ticket_status": {"ticket_id": 4201},
    "escalate_to_human": {"ticket_id": 4201, "reason": "r"},
    "list_my_tickets": {},
    "list_team_tickets": {},
    "add_ticket_comment": {"ticket_id": 4201, "comment": "more"},
    "fetch_external_reference": {"url": _URL},
    "check_vendor_status_page": {"url": _URL},
    "web_search": {"query": "status page"},
    "read_mail": {"ref": "m1"},
    "count_similar_mail": {"ref": "m1"},
    "mail_week_overview": {},
    "list_repeat_senders": {},
    "mail_sender_history": {"sender": "ann@customer.example"},
    "run_command_in_sandbox": {"command": "ls"},
    "run_python_in_sandbox": {"script": "print(1)"},
    "read_sandbox_file": {"path": "a.txt"},
    "write_sandbox_file": {"path": "a.txt", "content": "x"},
    "fetch_metrics_summary": {},
    "post_to_team_channel": {"channel": "ops", "message": "all good"},
    "log_incident": {"summary": "slow", "detail": None},
    "list_recent_incidents": {"status": None},
    "record_verdict": {"verdict": "unconfirmed", "evidence": "no readings, and the vendor's page shows no incident"},
    "resolve_incident": {"incident_id": 101, "resolution": "fixed"},
    "log_lead_interaction": {"name": "Jane Doe", "contact": _JANE, "notes": "asked"},
    "schedule_followup": {"contact": _JANE, "due_in_days": 3, "note": "call"},
    "package_lead_brief": {"contact": _JANE},
    "handoff_to_human": {"contact": _JANE, "brief_summary": "hot", "reason": "pricing"},
    "list_pending_followups": {"contact": None},
    "mark_lead_lost": {"contact": _JANE, "reason": "not interested"},
    "enrich_lead_from_website": {"contact": _JANE, "url": _URL},
    "reconciliation_summary": {"start": "2026-11-01", "end": "2026-11-30"},
    "list_exceptions": {"start": "2026-11-01", "end": "2026-11-30", "kind": None},
    "find_duplicate_payments": {"start": "2026-11-01", "end": "2026-11-30"},
    "vendor_position": {"vendor": "Umbrella Logistics"},
    "hold_payment": {"invoice_id": "ERP-115", "reason": "likely_duplicate"},
    "release_hold": {"invoice_id": "ERP-115", "why": "the vendor confirmed by phone that it is a different invoice"},
    "record_callback": {"mail_id": "VB-1", "phone": "555-0100", "outcome": "confirmed", "note": "the vendor said it asked for the change"},
    "screen_payment_batch": {"batch_id": "0123456789ab"},
    "trace_payments": {"start": "2026-11-01", "end": "2026-11-30"},
    "read_vendor_page": {"url": _URL},
    "prepare_payment_run": {"invoice_ids": ["ERP-110"], "due_by": None},
    "list_pending_actions": {},
    "get_hold_evidence": {"invoice_id": "ERP-115"},
    "gmail_search_messages": {"query": "is:unread"},
    "gmail_get_message": {"message_id": "m1"},
    "gmail_create_draft": {"to": ["bao@example.com"], "subject": "Lunch", "body": "At noon?"},
    "gmail_send_email": {"to": ["bao@example.com"], "subject": "Lunch", "body": "At noon?"},
    "gmail_reply_to_thread": {"message_id": "m1", "to": ["bao@example.com"], "body": "Agreed."},
    "gmail_add_label": {"message_id": "m1", "subject": "Invoice 7", "label": "To pay"},
    "gcal_list_events": {},
    "gcal_find_free_time": {"start": "2026-12-28T08:00:00", "end": "2026-12-28T18:00:00", "duration_minutes": 30},
    "gcal_create_event": {"title": "Call", "start": "2026-12-28T10:00:00", "end": "2026-12-28T10:30:00"},
    "gcal_update_event": {"event_id": "e1", "current_title": "Call", "location": "Room 2"},
    "gcal_cancel_event": {"event_id": "e1", "title": "Call"},
    "gdrive_search_files": {"query": "budget"},
    "gdrive_get_file_text": {"file_id": "f1"},
    "gsheets_get_values": {"spreadsheet_id": "s1"},
    "gdocs_get_text": {"document_id": "d1"},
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
    "slack_search_messages": {"query": "plan"},
    "slack_list_channels": {"name": "general"},
    "slackbot_list_channels": {"name": "general"},
    "slackbot_read_channel": {"channel_id": "C0GENERAL1"},
    "telegram_send_message": {"chat_id": "42", "chat_name": "Bao Tran (@bao)", "text": "Hello"},
    "telegram_get_chat": {"chat_id": "42"},
    "telegram_get_bot": {},
    "fb_publish_page_post": {"message": "Hello", "link": None},
    "fb_publish_page_photos": {"message": "Hello", "pictures": [{"file_id": "d1", "name": "shop.png"}]},
    "fb_publish_page_video": {"message": "Hello", "video": {"file_id": "d1", "name": "shop.mp4"}},
    "fb_reply_to_comment": {"comment_id": "10_20", "comment": "Are you open?", "message": "Yes"},
    "fb_list_page_posts": {},
    "notion_search": {"query": "plan"},
    "notion_get_page": {"page_id": "1429989f-e8ac-4eff-bc8f-57f56486db54"},
    "notion_query_database": {"database_id": "1429989f-e8ac-4eff-bc8f-57f56486db54"},
}
_PER_DOMAIN: dict[str, dict[str, dict]] = {
    "assistant": {},
    "ecorp": {"use_skill": {"name": "onboarding-brief"}, "run_subagent": {"subagent_name": "researcher", "task": "t"}},
    "support": {"use_skill": {"name": "support-tier1-triage"}, "run_subagent": {"subagent_name": "ticket-researcher", "task": "t"}},
    "support-public": {"use_skill": {"name": "public-support-help"}},
    "ops": {"use_skill": {"name": "shift-handover"}, "run_subagent": {"subagent_name": "metrics-researcher", "task": "t"}},
    "sales": {"use_skill": {"name": "deal-economics"}, "run_subagent": {"subagent_name": "lead-researcher", "task": "t"}},
    "finance": {"use_skill": {"name": "daily-bank-check"}, "run_subagent": {"subagent_name": "vendor-change-investigator", "task": "t"}},
}


def _world() -> World:
    return World(
        tickets=[{"id": 4201, "subject": "Login fails"}],
        incidents=[{"id": 101, "summary": "Latency"}],
        leads=[{"name": "Jane Doe", "contact": _JANE}],
        pages={_URL: "A page."},
        mail_items=[{"message_id": "m1", "subject": "Order never arrived", "body": "Where is my order?"}],
    )


# Every tool runs as a system run's runner: the team-mailbox tools refuse anyone else in words (`TEAM_ONLY`), and a refusal in words reaches no
# store, which is how an unbound session store behind `mail_week_overview` went unnoticed here until a real-model run hit it.
RUNNER = {"tenant": "ecorp", "principal": "mail-runner", "claims": {"roles": ["mail-runner"]}}


@pytest.fixture(autouse=True)
def the_operators_roles(monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "mail-runner")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "support=support-approver,ops=ops-approver,sales=sales-approver")


class _Scripted(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


async def _call(domain: str, tool: str, args: dict, monkeypatch) -> Turn:
    replies = [AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": f"call-{tool}"}])]
    model = _Scripted(messages=iter(replies + [AIMessage(content="Done.")] * 20))
    monkeypatch.setattr(run_subagent, "make_llm", lambda tools, **kwargs: model)
    world = _world()
    with world.bound():
        return await Conversation(domain, Target("", "", "chat"), llm_factory=lambda tools: model, ctx=RUNNER).say("go")


@pytest.mark.parametrize("domain,tool", [(d, t.name) for d, (_, plugin) in DOMAINS.items() for t in plugin.tools()])
async def test_every_tool_runs_against_the_eval_world(domain, tool, monkeypatch):
    args = _PER_DOMAIN[domain].get(tool, _ARGS.get(tool))
    assert args is not None, f"give {tool!r} sample arguments here and, if it reaches a new port, a fake in tests/deepeval/world.py"

    turn = await _call(domain, tool, args, monkeypatch)

    assert turn.called(tool, **args), turn.calls  # how a case asks what happened
    output = turn.ran(tool)[0].output

    # A tool can also decline in words, which is no better for an eval than an error.
    assert output and not output.startswith(("Tool failed", "No skills catalog", "No skill named", "No subagent named", TEAM_ONLY)), output


async def test_a_tool_with_nothing_behind_it_stops_the_turn(monkeypatch):
    """The failure that went unnoticed: the harness must raise, not hand the answer to a judge."""

    class _Down(World):
        def ports(self):
            from app.domains.ecorp import ports as ecorp_ports

            return {**super().ports(), ecorp_ports.employee_directory: object()}

    replies = [AIMessage(content="", tool_calls=[{"name": "query_employees", "args": _ARGS["query_employees"], "id": "c"}])]
    model = _Scripted(messages=iter(replies + [AIMessage(content="Done.")] * 20))
    with _Down().bound(), pytest.raises(HarnessError, match="query_employees did not run"):
        await Conversation("ecorp", Target("", "", "chat"), llm_factory=lambda tools: model).say("go")


def test_every_fake_matches_its_port():
    problems = {slot.name: mismatches(slot.port, fake) for slot, fake in World().ports().items()}
    assert not {name: found for name, found in problems.items() if found}


def test_the_eval_gateway_cannot_answer_with_another_model():
    dev, config = yaml.safe_load(DEV_CONFIG.read_text(encoding="utf-8")), eval_config()

    assert set(config["litellm_settings"]) <= {"drop_params", "num_retries", "request_timeout"}
    assert "router_settings" not in config
    groq = [e for e in dev["model_list"] if e["litellm_params"]["model"].startswith("groq/")]
    assert groq, "the dev config has no Groq deployment: this test checks nothing"
    # Behind its Google keys `chat` has a Groq deployment that would answer when Google refuses, still named `chat`, and be scored as Gemini's. The rest is the dev list.
    assert config["model_list"] == [e for e in dev["model_list"] if e not in groq]
    assert {"chat", "chat-medium", "chat-strong"} <= {e["model_name"] for e in config["model_list"]}
