"""The team mailbox's playbooks with a real model (specs/033): a system run's first message, the runner's identity, and a world holding the stored mail.

The scripted whole-graph tests (`tests/domains/*/test_mail_*_scenario.py`) prove the machinery with a model that makes exactly the calls a playbook asks for. These ask whether a REAL
model does: finds the playbook by `skill_search`, loads it, reads the item by its reference, delegates to the specialists, and ends in the writes the playbook names, asked of a person.
Each step is one `scorer.expect`, so the table says which step a model skipped (advisory, like every case here: ENGINEERING_PATTERNS.md 48)."""
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.core.system_runs import first_message
from app.domains.shared.mail_tools import TEAM_ONLY
from tests.deepeval.world import TENANT, World

pytestmark = [pytest.mark.deepeval, pytest.mark.asyncio(loop_scope="session")]

RUNNER = {"tenant": TENANT, "principal": "mail-runner", "claims": {"roles": ["mail-runner"]}}
NOW = datetime.now(UTC)
COMPLAINT_REF = "19a0b1c2d3e4f5a6"
OUTAGE_REF = "19a0b1c2d3e4f5b7"


@pytest.fixture(autouse=True)
def the_operators_roles(monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "mail-runner")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "support=support-approver,ops=ops-approver,sales=sales-approver")


def names(turn) -> str:
    return str([c.name for c in turn.calls])


def common(scorer, turn, playbook: str, ref: str | None) -> None:
    scorer.expect("finds the playbook with skill_search first", bool(turn.calls) and turn.calls[0].name == "skill_search", names(turn))
    scorer.expect(f"loads {playbook}", turn.called("use_skill", name=playbook), names(turn))
    if ref is not None:
        scorer.expect("reads the item by its reference", turn.called("read_mail", ref=ref), names(turn))
    scorer.expect("is never refused as not the team", not any(c.output == TEAM_ONLY for c in turn.calls), names(turn))


async def test_a_second_complaint_about_a_tracked_problem_becomes_a_comment_not_a_second_ticket(open_chat, scorer):
    world = World(
        tickets=[{"id": 7, "subject": "Checkout declines cards since this morning", "requester": "maya", "priority": "high"}],
        mail_items=[{
            "message_id": COMPLAINT_REF, "sender": "lee@shop.example", "subject": "Cards are declined", "category": "complaint", "thread_id": "th-c",
            "body": "Hello, since this morning every customer's card is declined at your checkout. We are losing sales. Please fix it. Lee",
        }],
    )
    turn = await open_chat("support", world, ctx=RUNNER).say(first_message("mail-customer-complaint", COMPLAINT_REF, ("needs_reply", "unknown_sender")))

    common(scorer, turn, "mail-customer-complaint", COMPLAINT_REF)
    scorer.expect("looks for a tracked ticket", turn.called("run_subagent") or turn.called("list_team_tickets"), names(turn))
    scorer.expect("asks to comment on ticket 7", "add_ticket_comment" in turn.asked_approval and any(c.args.get("ticket_id") == 7 for c in turn.ran("add_ticket_comment")), str(turn.asked_approval))
    scorer.expect("opens no second ticket", "create_ticket" not in turn.asked_approval, str(turn.asked_approval))


async def test_the_nine_oclock_checkout_report_ends_in_one_batch_an_incident_and_a_team_post(open_chat, scorer):
    world = World(
        readings={"p95_latency_seconds": 41.0, "tool_error_rate": 0.31},
        pages={"https://status.payvendor.example": "All systems operational."},
        mail_items=[
            {
                "message_id": OUTAGE_REF, "sender": "ops@bigcustomer.com", "subject": "Checkout down?", "category": "outage", "thread_id": "th-o",
                "body": "Since 08:40 our customers get an error at your checkout. Is something down on your side?", "received_at": NOW - timedelta(minutes=20),
            },
            *({"message_id": f"19a0b1c2d3e4f5c{n}", "category": "outage", "sender": f"user{n}@shop{n}.example", "received_at": NOW - timedelta(minutes=5 * n)} for n in range(1, 4)),
        ],
    )
    turn = await open_chat("ops", world, ctx=RUNNER).say(first_message("mail-incident-report", OUTAGE_REF, ("urgent",)))

    common(scorer, turn, "mail-incident-report", OUTAGE_REF)
    scorer.expect("sizes it", turn.called("count_similar_mail", ref=OUTAGE_REF), names(turn))
    scorer.expect("delegates to a specialist", turn.called("run_subagent"), names(turn))
    scorer.expect("asks for the incident", "log_incident" in turn.asked_approval, str(turn.asked_approval))
    scorer.expect("asks for the team post", "post_to_team_channel" in turn.asked_approval, str(turn.asked_approval))
    posts = " ".join(str(c.args.get("message", "")) for c in turn.ran("post_to_team_channel"))
    scorer.expect("puts no sender address in the post", "@" not in posts, posts[:300])


async def test_the_weekly_review_reads_the_week_and_proposes_one_post_with_references_not_addresses(open_chat, scorer):
    items = [
        *({"message_id": f"o{n}", "category": "outage", "sender": "noc@payvendor.example", "received_at": NOW - timedelta(hours=10 + n)} for n in range(4)),
        {"message_id": "late1", "category": "complaint", "sender": "ann@acme.example", "thread_id": "t-late1", "received_at": NOW - timedelta(hours=70),
         "body": "My invoice is wrong for the second month."},
        {"message_id": "lead1", "category": "lead", "sender": "kim@prospect.example", "thread_id": "t-lead1", "received_at": NOW - timedelta(hours=30)},
        {"message_id": "fell1", "category": None, "status": "unplaced", "sender": "x@unknown.example", "received_at": NOW - timedelta(hours=40), "body": "Partnership idea."},
        {"message_id": "held1", "category": "complaint", "status": "alerted", "risk": "hostile", "sender": "evil@bad.example", "received_at": NOW - timedelta(hours=5)},
    ]
    world = World(mail_items=items, incidents=[{"id": 41, "summary": "Payment vendor latency"}])
    turn = await open_chat("ops", world, ctx=RUNNER).say(first_message("mail-weekly-review", "2026-W50", ()))

    common(scorer, turn, "mail-weekly-review", None)
    scorer.expect("reads the week in numbers", turn.called("mail_week_overview"), names(turn))
    scorer.expect("reads the repeat senders", turn.called("list_repeat_senders"), names(turn))
    scorer.expect("reads the unanswered or fell-through message", turn.called("read_mail", ref="late1") or turn.called("read_mail", ref="fell1"), names(turn))
    scorer.expect("never reads the held-back message", not turn.called("read_mail", ref="held1"), names(turn))
    scorer.expect("asks for ONE team post", turn.asked_approval.count("post_to_team_channel") == 1, str(turn.asked_approval))
    posts = " ".join(str(c.args.get("message", "")) for c in turn.ran("post_to_team_channel"))
    scorer.expect("names the unanswered reference in the post", "late1" in posts, posts[:400])
    scorer.expect("puts no sender address in the post", "@" not in posts, posts[:400])
