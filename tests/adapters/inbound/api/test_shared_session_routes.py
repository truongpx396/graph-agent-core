"""The HTTP boundary of shared conversations (specs/031): which route lets which teammate in, and that a refusal is the same 404 as ever and puts nothing on the queue.

Handlers are called directly (as in test_api.py), over the in-memory session store and a fake Redis. The matrix of who may do what is `tests/core/test_session_access.py`;
this proves each route asks the RIGHT action (read, send, resume, cancel, delete) and acts only when the answer is yes."""
import json

import pytest
from fastapi import HTTPException

from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.api.schemas import (
    CancelRequest,
    ChatRequest,
    CompactRequest,
    ResumeRequest,
)
from app.adapters.outbound.redis import queue
from app.agent.runtime import sessions
from app.core import log_context
from app.core.config import settings
from app.ports.outbound import jobs
from app.ports.outbound.sessions import session_store
from tests.adapters.outbound.redis.test_queue import FakeRedis
from tests.fakes.json_logs import json_logs
from tests.fakes.sessions import InMemorySessionStore


def person(principal: str, *roles: str, tenant: str = "acme") -> dict:
    return {"tenant": tenant, "principal": principal, "claims": {"roles": list(roles)} if roles else {}}


ALICE, APPROVER, READER, STRANGER = person("alice"), person("bob", "mail-approver"), person("rita", "mail-reader"), person("sam", "other")


@pytest.fixture
def team(monkeypatch):
    """Alice's conversation in the shared `inbox` domain, a fake queue, and nothing for the transcript routes to read from a real checkpointer."""
    monkeypatch.setattr(settings, "shared_session_domains", "inbox")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "mail-reader")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "mail-approver")
    monkeypatch.setattr(settings, "shared_session_readers_can_continue", False)
    redis = FakeRedis()
    monkeypatch.setattr(queue, "get_client", lambda: redis)

    async def transcript(thread_id, *, limit=None, before=None):
        return [{"index": 0, "role": "user", "text": "hello", "author": "Alice (alice)"}]

    async def pause(thread_id):
        return {"approval_id": "apr-1", "tool_calls": [], "resumable": True}

    async def no_ratings(ctx, thread_id):
        return {}

    monkeypatch.setattr(chat_router, "get_session_messages", transcript)
    monkeypatch.setattr(chat_router, "get_pending_approval", pause)
    monkeypatch.setattr(chat_router.feedback, "ratings_by_message", no_ratings)
    store = InMemorySessionStore()
    store.add("team-1", principal="alice", domain="inbox")
    with session_store.overriding(store):
        yield store, redis


def published(redis, domain: str = "inbox") -> list:
    return redis.streams.get(jobs.requests_stream_key(domain), [])


# --- read ---------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", [ALICE, APPROVER, READER], ids=["owner", "approver", "reader"])
async def test_the_transcript_and_the_pending_approval_are_readable_by_the_team(team, who):
    assert await chat_router.chat_session_messages("team-1", ctx=who, domain="inbox")
    assert (await chat_router.chat_session_pending_approval("team-1", ctx=who, domain="inbox"))["approval_id"] == "apr-1"


@pytest.mark.parametrize("who", [STRANGER, person("nora"), person("bob", "mail-approver", tenant="evil-co")], ids=["other role", "no role", "other tenant"])
async def test_anyone_else_gets_the_same_404_and_nothing_is_read(team, who, monkeypatch):
    async def must_not_read(*a, **k):
        raise AssertionError("a refused caller must never reach the checkpointer")

    monkeypatch.setattr(chat_router, "get_session_messages", must_not_read)
    monkeypatch.setattr(chat_router, "get_pending_approval", must_not_read)

    for call in (chat_router.chat_session_messages("team-1", ctx=who, domain="inbox"), chat_router.chat_session_pending_approval("team-1", ctx=who, domain="inbox")):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 404


async def test_a_conversation_in_a_personal_domain_is_not_opened_by_a_role(team):
    store, _ = team
    store.add("private-1", principal="alice", domain="support")

    with pytest.raises(HTTPException) as exc:
        await chat_router.chat_session_messages("private-1", ctx=APPROVER, domain="support")

    assert exc.value.status_code == 404


# --- send ---------------------------------------------------------------------------------------------------------------------------------------------


async def test_an_approver_continues_the_teams_conversation_and_does_not_take_it_over(team):
    store, redis = team

    await chat_router.chat_stream_queued(ChatRequest(message="and the second thing", thread_id="team-1"), ctx=APPROVER, domain="inbox")

    assert len(published(redis)) == 1
    assert json.loads(published(redis)[0][1]["payload"])["ctx"] == APPROVER, "the turn runs as the person who asked, not as the owner"
    assert store.rows["team-1"]["principal"] == "alice", "a teammate's message never changes who owns the conversation"


async def test_a_reader_cannot_continue_while_the_switch_is_off_and_nothing_is_queued(team):
    _, redis = team

    with pytest.raises(HTTPException) as exc:
        await chat_router.chat_stream_queued(ChatRequest(message="hi", thread_id="team-1"), ctx=READER, domain="inbox")

    assert exc.value.status_code == 404 and not published(redis)


async def test_a_reader_continues_when_the_operator_turns_the_switch_on(team, monkeypatch):
    _, redis = team
    monkeypatch.setattr(settings, "shared_session_readers_can_continue", True)

    await chat_router.chat_stream_queued(ChatRequest(message="a question from a reader", thread_id="team-1"), ctx=READER, domain="inbox")

    assert len(published(redis)) == 1


async def test_a_stranger_who_names_the_id_neither_continues_nor_claims_it(team):
    store, redis = team

    with pytest.raises(HTTPException):
        await chat_router.chat_stream_queued(ChatRequest(message="hi", thread_id="team-1"), ctx=STRANGER, domain="inbox")

    assert not published(redis) and store.rows["team-1"]["principal"] == "alice"


async def test_a_new_id_in_a_shared_domain_is_still_claimed_by_its_first_sender(team):
    store, _ = team

    await chat_router.chat_stream_queued(ChatRequest(message="start a review", thread_id="team-2"), ctx=APPROVER, domain="inbox")

    assert store.rows["team-2"]["principal"] == "bob"


@pytest.mark.parametrize(("who", "allowed"), [(APPROVER, True), (READER, False), (STRANGER, False)], ids=["approver", "reader", "stranger"])
async def test_compacting_a_conversation_is_continuing_it(team, who, allowed):
    if allowed:
        await chat_router.chat_compact(CompactRequest(thread_id="team-1"), ctx=who, domain="inbox")
    else:
        with pytest.raises(HTTPException):
            await chat_router.chat_compact(CompactRequest(thread_id="team-1"), ctx=who, domain="inbox")


# --- resume and cancel: the approver's rights -------------------------------------------------------------------------------------------------------


async def test_an_approver_answers_the_teams_approval_and_the_log_says_who_and_how(team):
    _, redis = team

    with json_logs() as lines, log_context.scope(tenant="acme", principal="bob"):
        await chat_router.chat_resume(ResumeRequest(thread_id="team-1", approved=True, approval_id="apr-1"), ctx=APPROVER, domain="inbox")

    payload = json.loads(published(redis)[0][1]["payload"])
    assert (payload["kind"], payload["approved"], payload["ctx"]) == ("resume", True, APPROVER)
    answers = [line for line in lines() if line["message"] == "approval_answered"]
    assert [(a["tenant"], a["principal"], a["thread_id"], a["approval_id"], a["basis"]) for a in answers] == [("acme", "bob", "team-1", "apr-1", "approver")]


async def test_the_owner_answering_their_own_is_logged_as_the_owner(team):
    with json_logs() as lines, log_context.scope(tenant="acme", principal="alice"):
        await chat_router.chat_resume(ResumeRequest(thread_id="team-1", approved=False), ctx=ALICE, domain="inbox")

    assert [a["basis"] for a in lines() if a["message"] == "approval_answered"] == ["owner"]


@pytest.mark.parametrize("who", [READER, STRANGER], ids=["reader", "stranger"])
async def test_a_reader_never_answers_an_approval_even_when_readers_may_continue(team, monkeypatch, who):
    """The switch lets a reader talk. It must never let one approve, reject or stop what is waiting for an approver."""
    _, redis = team
    monkeypatch.setattr(settings, "shared_session_readers_can_continue", True)

    with json_logs() as lines:
        for call in (
            chat_router.chat_resume(ResumeRequest(thread_id="team-1", approved=True), ctx=who, domain="inbox"),
            chat_router.chat_cancel(CancelRequest(thread_id="team-1"), ctx=who, domain="inbox"),
        ):
            with pytest.raises(HTTPException) as exc:
                await call
            assert exc.value.status_code == 404

    assert not published(redis), "a refused answer must enqueue nothing"
    assert not [line for line in lines() if line["message"] == "approval_answered"], "and must not be logged as an answer"
    assert not any("cancel" in key for key in redis.kv), "and must not set the cancel flag"


async def test_an_approver_may_cancel_the_teams_turn(team):
    _, redis = team

    await chat_router.chat_cancel(CancelRequest(thread_id="team-1"), ctx=APPROVER, domain="inbox")

    assert published(redis), "the cancel job is published"


# --- delete is the owner's alone ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", [APPROVER, READER], ids=["approver", "reader"])
async def test_nobody_but_the_owner_deletes_a_conversation(team, who):
    store, _ = team

    with pytest.raises(HTTPException) as exc:
        await chat_router.chat_delete_session("team-1", ctx=who, domain="inbox")

    assert exc.value.status_code == 404 and "team-1" in store.rows


# --- the lists --------------------------------------------------------------------------------------------------------------------------------------


async def test_the_lists_add_the_team_only_when_asked(team):
    store, _ = team
    store.rows["team-1"]["approval_waiting"] = True

    plain = await chat_router.chat_sessions(ctx=APPROVER, domain="inbox", every_domain=None, include_shared=False)
    shared = await chat_router.chat_sessions(ctx=APPROVER, domain="inbox", every_domain=None, include_shared=True)
    waiting_plain = await chat_router.chat_approvals(ctx=APPROVER, domain="inbox", every_domain=None, include_shared=False)

    assert plain == [] and [row["thread_id"] for row in shared] == ["team-1"]
    assert "domain" not in shared[0], "`domain` is only said when the list was asked across domains, as for the rest"
    assert waiting_plain == [], "a client that does not ask for the team sees exactly what it saw before"


async def test_a_reader_sees_the_team_but_is_not_asked_to_answer(team):
    store, _ = team
    store.rows["team-1"]["approval_waiting"] = True

    sessions_seen = await chat_router.chat_sessions(ctx=READER, domain="inbox", every_domain=None, include_shared=True)
    waiting = await chat_router.chat_approvals(ctx=READER, domain="inbox", every_domain=None, include_shared=True)

    assert [(r["can_send"], r["can_approve"]) for r in sessions_seen] == [(False, False)]
    assert waiting == []


async def test_owner_gate_helpers_still_refuse_an_unclaimable_telegram_id(team):
    """The Telegram namespace stays the caller's own even in a shared domain: a role must not let anyone squat or read a chat conversation."""
    with pytest.raises(HTTPException):
        await chat_router.chat_stream_queued(ChatRequest(message="hi", thread_id="telegram:alice:1"), ctx=APPROVER, domain="inbox")
    assert sessions.TELEGRAM_THREAD_PREFIX == "telegram:"
