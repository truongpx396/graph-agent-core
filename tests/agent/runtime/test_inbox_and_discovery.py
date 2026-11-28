"""What is waiting for a person, and what the runtime says it offers (specs/025, pattern 123)."""
from datetime import UTC, datetime, timedelta

import pytest

from app.agent.runtime import discovery, inbox
from app.domains.registry import DOMAINS
from app.ports.outbound.sessions import session_store
from tests.fakes.sessions import InMemorySessionStore

ALICE = {"tenant": "acme", "principal": "alice", "claims": {}}
NOW = datetime.now(UTC)


def _pause(**over):
    return {"tool_calls": [], "resumable": True, "approval_id": "apr_1", "items": [], "requested_at": NOW.isoformat(), **over}


@pytest.fixture
def store():
    sessions = InMemorySessionStore()
    sessions.add("mine-waiting", domain="ecorp", last_active_at=NOW - timedelta(hours=1))
    sessions.add("mine-idle", domain="ecorp", last_active_at=NOW)
    sessions.add("mine-support", domain="support", last_active_at=NOW - timedelta(days=1))
    sessions.add("someone-elses", principal="bob", domain="ecorp")
    sessions.add("another-tenants", tenant="globex", domain="ecorp")
    with session_store.overriding(sessions):
        yield sessions


@pytest.fixture
def asked(monkeypatch):
    """Which conversations were read; every one but `mine-idle` is paused."""
    read: list[str] = []

    async def pending(thread_id):
        read.append(thread_id)
        return None if thread_id == "mine-idle" else _pause()

    monkeypatch.setattr(inbox, "get_pending_approval", pending)
    return read


async def test_it_lists_only_the_callers_own_waiting_conversations_and_reads_no_others(store, asked):
    waiting = await inbox.pending_approvals(ALICE, "ecorp")

    assert [w["thread_id"] for w in waiting] == ["mine-waiting"]
    assert sorted(asked) == ["mine-idle", "mine-waiting"], "another person's conversation is never opened"
    assert (waiting[0]["domain"], waiting[0]["approval_id"], waiting[0]["session_title"]) == ("ecorp", "apr_1", "t")


async def test_every_domain_says_which_domain_each_is_in(store, asked):
    waiting = await inbox.pending_approvals(ALICE, None)

    assert [(w["thread_id"], w["domain"]) for w in waiting] == [("mine-waiting", "ecorp"), ("mine-support", "support")]


async def test_only_the_most_recently_active_conversations_are_looked_at(store, asked, monkeypatch):
    monkeypatch.setattr(inbox, "CHAT_APPROVALS_SCAN_LIMIT", 1)

    assert await inbox.pending_approvals(ALICE, "ecorp") == []
    assert asked == ["mine-idle"]


async def test_a_conversation_that_cannot_be_read_does_not_hide_the_others(store, monkeypatch):
    async def pending(thread_id):
        if thread_id == "mine-idle":
            raise ConnectionError("the checkpointer lost this one")
        return _pause()

    monkeypatch.setattr(inbox, "get_pending_approval", pending)

    assert [w["thread_id"] for w in await inbox.pending_approvals(ALICE, "ecorp")] == ["mine-waiting"]


async def test_a_caller_without_identity_is_told_of_nothing(store, asked):
    assert await inbox.pending_approvals(None, None) == [] and asked == []


def test_the_card_lists_every_domain_with_its_tools_and_their_tiers():
    card = discovery.runtime_card(version="4.3.0", api="/openapi.json", auth_mode="identity")

    agents = {agent["id"]: agent for agent in card["agents"]}
    assert sorted(agents) == sorted(DOMAINS)
    for name, (manifest, plugin) in DOMAINS.items():
        agent = agents[name]
        assert agent["display_name"] == manifest.display_name and agent["description"], name
        assert [t["name"] for t in agent["tools"]] == [t.name for t in plugin.tools()], name
        assert all(t["label"] and t["tier"] in ("read_only", "mutating", "outward") for t in agent["tools"]), name
    assert {t["name"]: t["tier"] for t in agents["support"]["tools"]}["create_ticket"] == "mutating"


def test_the_card_says_what_the_runtime_cannot_do():
    card = discovery.runtime_card(version="4.3.0", api="/openapi.json", auth_mode="headers")

    capabilities = card["capabilities"]
    assert (capabilities["steer"], capabilities["queued_followups"], capabilities["approvals"]["auto_approve"]) == (False, False, False)
    assert card["auth"] == {"mode": "headers", "door": False}
