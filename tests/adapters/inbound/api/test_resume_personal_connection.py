"""Only a personal account's owner answers a pause that would act through it (specs/038 US7, docs/ACCESS_PATTERNS.md 205).

Bob is an approver of the team's `inbox` domain, so he may answer Alice's pauses. A call that would send from Alice's own mailbox is the exception: he
gets a 403, for approving and rejecting alike, and nothing is queued. The same question asked by the worker is in
tests/agent/graph/test_connected_app_approval.py. Handlers are called directly, as in test_shared_session_routes.py, whose people these are.
"""
import json

import pytest
from fastapi import HTTPException

from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.api.schemas import (
    CancelRequest,
    PendingApproval,
    ResumeRequest,
)
from app.agent.runtime import inbox
from app.core import metrics
from tests.adapters.inbound.api.test_shared_session_routes import (
    ALICE,
    APPROVER,
    READER,
    published,
    team,
)
from tests.conftest import metric_value

__all__ = ["team"]  # the fixture: Alice's conversation `team-1` in the shared `inbox` domain, over a fake queue

ALICES = {"principal": "alice", "accounts": ["alice@example.com"]}


@pytest.fixture
def paused(team, monkeypatch):
    """Sets whose answer the pause on `team-1` needs; None is a team account, or no connected app at all."""
    _, redis = team

    def on(approvable_by):
        async def pause(thread_id):
            return {"approval_id": "apr-1", "tool_calls": [], "items": [], "resumable": True, "approvable_by": approvable_by}

        monkeypatch.setattr(chat_router, "get_pending_approval", pause)
        monkeypatch.setattr(inbox, "get_pending_approval", pause)
        return redis

    return on


def answer(who, *, approved=True):
    return chat_router.chat_resume(ResumeRequest(thread_id="team-1", approved=approved, approval_id="apr-1"), ctx=who, domain="inbox")


@pytest.mark.parametrize("approved", [True, False], ids=["approve", "reject"])
async def test_an_approver_who_does_not_own_the_account_gets_a_403_and_nothing_is_queued(paused, approved):
    redis = paused(ALICES)
    before = metric_value(metrics.agent_human_approval_total, decision="not_owner")

    response = await answer(APPROVER, approved=approved)

    body = json.loads(response.body)
    assert response.status_code == 403 and not published(redis)
    assert body["code"] == "approval_owner_only" and body["details"]["kind"] == "blocked"
    assert "alice@example.com" in body["message"]
    assert metric_value(metrics.agent_human_approval_total, decision="not_owner") == before + 1


@pytest.mark.parametrize("approved", [True, False], ids=["approve", "reject"])
async def test_the_owner_answers_it(paused, approved):
    redis = paused(ALICES)

    await answer(ALICE, approved=approved)

    assert json.loads(published(redis)[0][1]["payload"])["approved"] is approved


async def test_the_conversations_owner_does_not_answer_for_a_teammates_account(paused):
    """Bob continued Alice's conversation and it acts through Bob's mailbox: it is Bob's to answer, not hers."""
    redis = paused({"principal": "bob", "accounts": ["bob@example.com"]})

    assert (await answer(ALICE)).status_code == 403 and not published(redis)
    await answer(APPROVER)
    assert len(published(redis)) == 1


async def test_a_team_account_is_answered_by_any_approver_as_before(paused):
    redis = paused(None)

    await answer(APPROVER)

    assert len(published(redis)) == 1


async def test_owning_the_account_gives_no_right_to_answer_the_conversation(paused):
    """It only takes approvers away: a reader whose account it is still has no approver's role."""
    redis = paused({"principal": "rita", "accounts": ["rita@example.com"]})

    with pytest.raises(HTTPException) as refused:
        await answer(READER)

    assert refused.value.status_code == 404 and not published(redis)


async def test_a_pause_that_names_nobody_who_could_answer_is_refused_to_everyone(paused):
    redis = paused({"principal": None, "accounts": ["alice@example.com", "bob@example.com"]})

    assert (await answer(ALICE)).status_code == 403 and (await answer(APPROVER)).status_code == 403
    assert not published(redis)


async def test_an_approver_can_still_stop_it(paused):
    """Stopping runs nothing, and is how the team goes on when the account's owner is away."""
    redis = paused(ALICES)

    await chat_router.chat_cancel(CancelRequest(thread_id="team-1"), ctx=APPROVER, domain="inbox")

    assert len(published(redis)) == 1


@pytest.mark.parametrize(("who", "you"), [(ALICE, True), (APPROVER, False), (READER, False)], ids=["owner", "approver", "reader"])
async def test_a_reader_of_the_pause_is_told_whether_it_is_theirs_and_never_whose_id_it_is(paused, who, you):
    paused(ALICES)

    shown = PendingApproval.model_validate(await chat_router.chat_session_pending_approval("team-1", ctx=who, domain="inbox"))

    assert shown.approvable_by.model_dump() == {"accounts": ["alice@example.com"], "you": you}


async def test_the_live_event_says_the_same(paused):
    event = {"type": "approval_required", "tool_calls": [], "approvable_by": ALICES}

    async def events():
        yield "1-0", event

    async def seen(principal):
        (frame,) = [frame async for frame in chat_router._sse_frames(events(), 5, principal)]
        return json.loads(frame.split("data: ", 1)[1])["approvable_by"]

    assert await seen("alice") == {"accounts": ["alice@example.com"], "you": True}
    assert await seen("bob") == {"accounts": ["alice@example.com"], "you": False}
    assert (await seen(""))["you"] is False


async def test_what_waits_for_a_person_leaves_out_what_only_somebody_else_may_answer(paused):
    paused(ALICES)
    assert [row["thread_id"] for row in await inbox.pending_approvals(ALICE, "inbox")] == ["team-1"]
    assert await inbox.pending_approvals(APPROVER, "inbox", include_shared=True) == []

    paused({"principal": "bob", "accounts": ["bob@example.com"]})
    assert await inbox.pending_approvals(ALICE, "inbox") == []
    assert [row["thread_id"] for row in await inbox.pending_approvals(APPROVER, "inbox", include_shared=True)] == ["team-1"]
