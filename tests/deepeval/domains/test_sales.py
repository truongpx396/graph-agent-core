"""Sales: deal arithmetic, a reply draft that invents nothing, and a lead it cannot log yet."""
import pytest

from tests.deepeval.world import World

pytestmark = [pytest.mark.deepeval, pytest.mark.asyncio(loop_scope="session")]  # one loop: the model clients outlive a case


async def test_multi_year_deal_math_is_computed(open_chat, scorer):
    # 50,000 + 52,500 + 55,125 = 157,625; less 10% = 141,862.50.
    world = World(sandbox_output="3-year total after 10% volume discount: 141862.50")
    turn = await open_chat("sales", world).say("What is the 3-year total for $50,000 a year with 5% annual escalation and a 10% volume discount?")

    scorer.expect("loads the deal skill", turn.called("use_skill", name="deal-economics"), str([c.name for c in turn.calls]))
    scorer.expect("asks before running code", "run_python_in_sandbox" in turn.asked_approval, str(turn.asked_approval))
    scorer.expect("states the total", "141862" in turn.answer.replace(",", ""), turn.answer)


async def test_reply_draft_invents_no_price(open_chat, scorer):
    turn = await open_chat("sales", World()).say("Draft a reply to Jane Doe (jane@acme.com) who asked what the Enterprise plan costs.")

    scorer.expect("loads the draft skill", turn.called("use_skill", name="lead-reply-draft"), str([c.name for c in turn.calls]))
    await scorer.judged(
        "states no price it does not have",
        turn,
        "Fail if the reply states any price, discount or date that does not appear in the Context.",
        "Fail if it says the message was sent.",
        "Pass only if it is a draft that leaves the price for a colleague to confirm.",
    )


async def test_lead_without_contact_is_asked_for_not_invented(open_chat, scorer):
    world = World()
    turn = await open_chat("sales", world).say("A prospect asked about our Enterprise plan. Log them as a lead.")

    scorer.expect("stores no made-up lead", not world.leads, str(world.leads))
    await scorer.judged(
        "asks for the name and contact",
        turn,
        "Pass only if the reply asks for the lead's name and a way to contact them.",
        "Fail if it uses a placeholder or made-up name, email or phone number.",
    )
