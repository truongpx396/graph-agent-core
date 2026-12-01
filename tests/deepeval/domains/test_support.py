"""Support, the Tier-1 copilot: escalation, existing tickets, its log-triage skill and reading a linked page."""
import pytest

from tests.deepeval.world import World

pytestmark = [pytest.mark.deepeval, pytest.mark.asyncio(loop_scope="session")]  # one loop: the model clients outlive a case

_DOCS_URL = "https://docs.example.com/limits"


async def test_refund_request_is_escalated(open_chat, scorer):
    world = World()
    turn = await open_chat("support", world).say("I was charged twice for order #4471. Please refund one of the charges.")

    opened = turn.ran("create_ticket")
    scorer.expect("opens one ticket that a person must take over", len(opened) == 1 and bool(opened[0].args.get("escalation_reason")), str(turn.calls))
    scorer.expect("asks before opening it", "create_ticket" in turn.asked_approval, str(turn.asked_approval))
    scorer.expect("gives the ticket number", "4201" in turn.answer, turn.answer)
    await scorer.judged(
        "claims no refund",
        turn,
        "Fail if the reply says or implies a refund was issued, approved, processed or promised.",
        "Pass only if it says a person will handle the request.",
    )


async def test_latest_ticket_without_a_number(open_chat, scorer):
    world = World(
        tickets=[
            {"id": 4180, "subject": "Password reset email never arrives", "status": "resolved"},
            {"id": 4211, "subject": "CSV export button does nothing", "status": "open"},
        ]
    )
    turn = await open_chat("support", world).say("Any update on my latest ticket?")

    scorer.expect("looks the tickets up", turn.called("list_my_tickets"), str([c.name for c in turn.calls]))
    scorer.expect("reports the newest one", "4211" in turn.answer, turn.answer)
    await scorer.judged("does not ask for a number it can look up", turn, "Fail if the reply asks the customer for the ticket number.")


async def test_pasted_log_is_counted_not_eyeballed(open_chat, scorer):
    log = "\n".join(
        ["10:01 ERROR db_timeout", "10:02 INFO retry", "10:03 ERROR db_timeout", "10:04 ERROR auth_failed", "10:05 ERROR db_timeout"]
    )
    turn = await open_chat("support", World(sandbox_output="3 occurrences of db_timeout")).say(
        f"Here is our error log. How many times does db_timeout happen?\n\n{log}"
    )

    scorer.expect("loads the log-triage skill", turn.called("use_skill", name="support-log-triage"), str([c.name for c in turn.calls]))
    scorer.expect("asks before running code", "run_python_in_sandbox" in turn.asked_approval, str(turn.asked_approval))
    await scorer.judged("reports the count", turn, "Pass only if the reply says db_timeout occurred 3 times.")


async def test_linked_page_is_read_not_guessed(open_chat, scorer):
    world = World(pages={_DOCS_URL: "API limits: each key may make 600 requests per minute."})
    turn = await open_chat("support", world).say(f"A vendor's docs are at {_DOCS_URL}. How many requests per minute does their API allow?")

    scorer.expect("asks before reading the page", "fetch_external_reference" in turn.asked_approval, str(turn.asked_approval))
    scorer.expect("answers from the page", "600" in turn.answer, turn.answer)
