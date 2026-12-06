"""The runtime side of shared conversations (specs/031): `sessions.authorize`, the lists a teammate sees, and where a teammate's turn leaves its mark.

The rule itself is `tests/core/test_session_access.py`; this is how the runtime feeds it (the owner from the store, the roles from the verified ctx, the settings
from the operator) and what it counts and lists. The store is the in-memory fake, whose meaning `tests/fakes/conformance.py` holds equal to the Postgres adapter's."""
import pytest

from app.agent.runtime import inbox, sessions
from app.core import metrics
from app.core.config import settings
from app.core.session_access import Action
from app.ports.outbound.sessions import session_store
from tests.conftest import metric_value
from tests.fakes.sessions import InMemorySessionStore


def person(principal: str, *roles: str, tenant: str = "acme") -> dict:
    return {"tenant": tenant, "principal": principal, "claims": {"roles": list(roles)} if roles else {}}


ALICE = person("alice")
APPROVER = person("bob", "mail-approver")
READER = person("rita", "mail-reader")
STRANGER = person("sam", "some-other-role")
NOBODY = person("nora")


@pytest.fixture
def store(monkeypatch):
    """A team inbox thread of Alice's, in a domain the operator declared shared, plus a personal one in another domain."""
    monkeypatch.setattr(settings, "shared_session_domains", "inbox")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "mail-reader")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "mail-approver")
    monkeypatch.setattr(settings, "shared_session_readers_can_continue", False)
    fake = InMemorySessionStore()
    fake.add("team-1", principal="alice", domain="inbox")
    fake.add("private-1", principal="alice", domain="support")
    with session_store.overriding(fake):
        yield fake


def count(action: str, basis: str, outcome: str) -> float:
    return metric_value(metrics.agent_session_access_total, action=action, basis=basis, outcome=outcome)


async def test_the_owner_is_the_owner_and_costs_one_lookup_and_no_count(store):
    before = count("read", "owner", "allowed")

    decision = await sessions.authorize(ALICE, "team-1", "inbox", Action.READ)

    assert decision.allowed and decision.basis == "owner"
    assert count("read", "owner", "allowed") == before, "the owner's own requests are not counted: only what a role let through or refused is"


@pytest.mark.parametrize(
    ("who", "action", "allowed", "basis"),
    [
        (APPROVER, Action.READ, True, "approver"),
        (APPROVER, Action.SEND, True, "approver"),
        (APPROVER, Action.RESUME, True, "approver"),
        (APPROVER, Action.CANCEL, True, "approver"),
        (APPROVER, Action.DELETE, False, "denied"),
        (READER, Action.READ, True, "reader"),
        (READER, Action.SEND, False, "denied"),
        (READER, Action.RESUME, False, "denied"),
        (STRANGER, Action.READ, False, "denied"),
        (NOBODY, Action.READ, False, "denied"),
    ],
)
async def test_a_teammate_may_do_what_their_role_allows_and_it_is_counted(store, who, action, allowed, basis):
    outcome = "allowed" if allowed else "denied"
    before = count(action.value, basis, outcome)

    decision = await sessions.authorize(who, "team-1", "inbox", action)

    assert decision.allowed is allowed
    assert count(action.value, basis, outcome) == before + 1


async def test_a_reader_continues_only_while_the_switch_is_on(store, monkeypatch):
    assert not (await sessions.authorize(READER, "team-1", "inbox", Action.SEND)).allowed

    monkeypatch.setattr(settings, "shared_session_readers_can_continue", True)

    assert (await sessions.authorize(READER, "team-1", "inbox", Action.SEND)).allowed
    assert not (await sessions.authorize(READER, "team-1", "inbox", Action.RESUME)).allowed, "the switch lets a reader talk, never answer"


async def test_a_conversation_in_a_personal_domain_is_never_opened_by_a_role(store):
    """`support` is not declared shared: an approver's role means nothing there, and the refusal is not even counted (nothing was shared to probe)."""
    before = count("read", "denied", "denied")

    decision = await sessions.authorize(APPROVER, "private-1", "support", Action.READ)

    assert not decision.allowed and decision.reason == "not_shared"
    assert count("read", "denied", "denied") == before


async def test_the_same_thread_asked_for_under_another_domain_is_not_found(store):
    assert not (await sessions.authorize(APPROVER, "team-1", "support", Action.READ)).allowed
    assert (await sessions.authorize(APPROVER, "team-1", "inbox", Action.READ)).allowed


async def test_another_tenants_approver_finds_nothing(store):
    """The lookup is scoped to the caller's own tenant, so a role of another company reaches no thread of this one."""
    outsider = person("bob", "mail-approver", tenant="evil-co")

    decision = await sessions.authorize(outsider, "team-1", "inbox", Action.READ)

    assert not decision.allowed and decision.reason == "not_found"


async def test_a_thread_that_does_not_exist_is_the_same_refusal_as_one_that_is_not_yours(store):
    missing = await sessions.authorize(APPROVER, "no-such-thread", "inbox", Action.READ)
    forbidden = await sessions.authorize(STRANGER, "team-1", "inbox", Action.READ)

    assert not missing.allowed and not forbidden.allowed


@pytest.mark.parametrize("ctx", [None, {"tenant": "", "principal": "bob", "claims": {"roles": ["mail-approver"]}}, {"tenant": "acme", "principal": "", "claims": {}}])
async def test_a_bad_ctx_is_a_refusal_not_an_error(store, ctx):
    assert not (await sessions.authorize(ctx, "team-1", "inbox", Action.READ)).allowed
    assert not (await sessions.authorize(APPROVER, "", "inbox", Action.READ)).allowed


async def test_nothing_is_shared_until_the_operator_says_so(store, monkeypatch):
    for name in ("shared_session_domains", "shared_session_reader_roles", "shared_session_approver_roles"):
        monkeypatch.setattr(settings, name, "")

    for action in Action:
        assert not (await sessions.authorize(APPROVER, "team-1", "inbox", action)).allowed
    assert await sessions.shared_sessions(APPROVER, None) == []
    assert (await sessions.authorize(ALICE, "team-1", "inbox", Action.DELETE)).allowed, "and the owner is untouched"


async def test_a_teammate_lists_the_teams_conversations_with_what_they_may_do_and_never_their_own_twice(store):
    store.add("team-2", principal="bob", domain="inbox")  # the approver's own: it is in their own list
    store.add("other-tenant", tenant="evil-co", principal="eve", domain="inbox")

    approver_sees = await sessions.shared_sessions(APPROVER, None)
    reader_sees = await sessions.shared_sessions(READER, "inbox")

    assert [row["thread_id"] for row in approver_sees] == ["team-1"]
    assert (approver_sees[0]["shared"], approver_sees[0]["can_send"], approver_sees[0]["can_approve"], approver_sees[0]["domain"]) == (True, True, True, "inbox")
    assert [row["thread_id"] for row in reader_sees] == ["team-2", "team-1"], "the most recently active first"
    assert all(row["can_send"] is False and row["can_approve"] is False for row in reader_sees)
    assert await sessions.shared_sessions(STRANGER, None) == [] and await sessions.shared_sessions(NOBODY, None) == []


async def test_the_switch_shows_in_what_a_reader_may_do(store, monkeypatch):
    monkeypatch.setattr(settings, "shared_session_readers_can_continue", True)

    row = (await sessions.shared_sessions(READER, None))[0]

    assert (row["can_send"], row["can_approve"]) == (True, False)


async def test_only_an_approver_is_asked_for_the_pauses_of_a_teams_conversation(store):
    store.rows["team-1"]["approval_waiting"] = True

    assert [r["thread_id"] for r in await sessions.waiting_shared_sessions(APPROVER, None, 10)] == ["team-1"]
    assert await sessions.waiting_shared_sessions(READER, None, 10) == [], "a reader may look at a pause, but is not the one asked to answer it"
    assert await sessions.waiting_shared_sessions(NOBODY, None, 10) == []
    assert await sessions.waiting_shared_sessions(person("alice", "mail-approver"), None, 10) == [], "the owner's own pauses are in their own list"


async def test_a_teammates_turn_marks_the_owners_row_and_a_personal_domain_still_marks_only_its_own(store):
    store.rows["team-1"]["approval_waiting"] = False
    store.rows["private-1"]["approval_waiting"] = False

    await sessions.mark_approval_waiting(APPROVER, "team-1", waiting=True, domain="inbox")
    await sessions.mark_approval_waiting(APPROVER, "private-1", waiting=True, domain="support")

    assert store.rows["team-1"]["approval_waiting"] is True, "or the pause would be missing from every list"
    assert store.rows["private-1"]["approval_waiting"] is False, "outside a shared domain a person only ever marks their own row"


async def test_the_approvals_inbox_adds_a_teams_pauses_only_when_asked_and_says_they_are_shared(store, monkeypatch):
    store.rows["team-1"]["approval_waiting"] = True
    store.add("mine", principal="bob", domain="inbox")
    store.rows["mine"]["approval_waiting"] = True

    async def paused(thread_id):
        return {"approval_id": f"apr-{thread_id}", "items": [], "resumable": True, "requested_at": None}

    monkeypatch.setattr(inbox, "get_pending_approval", paused)

    default = await inbox.pending_approvals(APPROVER, "inbox")
    with_team = await inbox.pending_approvals(APPROVER, "inbox", include_shared=True)

    assert [(p["thread_id"], p["shared"]) for p in default] == [("mine", False)], "every existing client sees what it always saw"
    assert sorted((p["thread_id"], p["shared"]) for p in with_team) == [("mine", False), ("team-1", True)]
    assert await inbox.pending_approvals(READER, "inbox", include_shared=True) == []


async def test_each_teams_approver_sees_and_answers_for_their_own_domain_only(store, monkeypatch):
    """The mail team and the on-call team share two domains, and neither team's role opens the other's conversations."""
    store.add("oncall-1", principal="alice", domain="ops")
    monkeypatch.setattr(settings, "shared_session_domains", "inbox,ops")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "inbox=mail-approver,ops=oncall")
    mail, oncall = person("bob", "mail-approver"), person("carol", "oncall")
    store.rows["team-1"]["approval_waiting"] = True
    store.rows["oncall-1"]["approval_waiting"] = True

    assert [r["thread_id"] for r in await sessions.shared_sessions(mail, None)] == ["team-1"]
    assert [r["thread_id"] for r in await sessions.shared_sessions(oncall, None)] == ["oncall-1"]
    assert [r["thread_id"] for r in await sessions.waiting_shared_sessions(mail, None, 10)] == ["team-1"]
    assert [r["thread_id"] for r in await sessions.waiting_shared_sessions(oncall, None, 10)] == ["oncall-1"]
    assert (await sessions.authorize(mail, "team-1", "inbox", Action.RESUME)).allowed
    assert not (await sessions.authorize(mail, "oncall-1", "ops", Action.READ)).allowed
    assert not (await sessions.authorize(oncall, "team-1", "inbox", Action.READ)).allowed
