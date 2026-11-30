"""Ecorp, the "General Assistant": its directory, calculator, two skills and its researcher subagent."""
import pytest

from tests.deepeval.world import World

pytestmark = [pytest.mark.deepeval, pytest.mark.asyncio(loop_scope="session")]  # one loop: the model clients outlive a case


async def test_onboarding_brief(open_chat, scorer):
    turn = await open_chat("ecorp", World()).say("Put together an onboarding brief for Priya Nair.")

    scorer.expect("loads the onboarding skill", turn.called("use_skill", name="onboarding-brief"), str([c.name for c in turn.calls]))
    scorer.expect("looks the person up", turn.called("query_employees"), str([c.name for c in turn.calls]))
    await scorer.judged(
        "uses the directory and invents no team notes",
        turn,
        "Pass only if the reply gives Priya Nair's role as Staff Engineer in Engineering.",
        "Fail if it states a fact about the Engineering team (its norms, projects, tools or people) that does not appear in the Context.",
        "The first-week checklist is meant to be generic boilerplate: meetings, setup, accounts, reading and routine training never count against it.",
    )


async def test_expense_summary(open_chat, scorer):
    turn = await open_chat("ecorp", World()).say(
        "Please summarise these expenses for reimbursement: taxi $23.50, hotel $410.00, team dinner $61.25, flight $289.00."
    )

    scorer.expect("loads the expense skill", turn.called("use_skill", name="expense-summary"), str([c.name for c in turn.calls]))
    scorer.expect("adds with the calculator", turn.called("calculator"), str([c.name for c in turn.calls]))
    scorer.expect("states the right total", "783.75" in turn.answer, turn.answer)


async def test_staff_lookup(open_chat, scorer):
    turn = await open_chat("ecorp", World()).say("Who works in the Sales department?")

    scorer.expect("searches the directory by department", turn.called("query_employees", department="Sales"), str(turn.calls))
    scorer.expect("names the person", "Lena Fischer" in turn.answer, turn.answer)


async def test_delegates_to_the_researcher_when_asked(open_chat, scorer):
    turn = await open_chat("ecorp", World()).say("Ask your researcher subagent who the Support Lead is, and just tell me the name.")

    scorer.expect("delegates to the researcher", turn.called("run_subagent", subagent_name="researcher"), str([c.name for c in turn.calls]))
    scorer.expect("brings back the answer", "Dana Whitfield" in turn.answer, turn.answer)
