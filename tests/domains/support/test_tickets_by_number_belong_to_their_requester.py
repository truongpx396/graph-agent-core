"""A ticket number is a reference the model passes (pattern 170; the same guard as `read_mail`'s, pattern 150).

Before: `get_ticket`, `escalate_ticket` and `add_comment` filtered by tenant only, so any person of a tenant could read another person's ticket (its notes and escalation
reason too), comment on it or escalate it by counting up from their own number. Harmless while a tenant held one company's staff; not once customers are people of it.
Now a caller reaches their own tickets, and the team (the runner and the domain's approvers) every requester's. The fake below keeps the real store's semantics, so these
tests prove the TOOL passes the right requester; the SQL itself is run against a real Postgres in tests/integration/test_support_tickets_by_requester_real_postgres.py."""
import pytest

from app.core.config import settings
from app.domains.support import tools as support_tools
from app.domains.support.ports import ticket_store

OWNER = {"tenant": "ecorp", "principal": "cust-1", "claims": {"roles": []}}
OTHER = {"tenant": "ecorp", "principal": "cust-2", "claims": {"roles": []}}
APPROVER = {"tenant": "ecorp", "principal": "maya", "claims": {"roles": ["support-approver"]}}
RUNNER = {"tenant": "ecorp", "principal": "mail-runner", "claims": {"roles": ["mail-runner"]}}
NO_SUCH_TICKET = "No ticket #404 found."


class _Tickets:
    """The store's contract: a ticket is reached when it is in the tenant AND the requester is None (the team) or is the one who opened it."""

    def __init__(self):
        self.rows = {7: {"id": 7, "requester": "cust-1", "status": "open", "priority": "normal", "subject": "Cannot log in", "escalation_reason": None, "notes": "tried a reset"}}
        self.comments: list[tuple[int, str]] = []
        self.escalated: list[int] = []
        self.asked_as: list[str | None] = []

    def _reach(self, ticket_id, requester):
        self.asked_as.append(requester)
        row = self.rows.get(ticket_id)
        return row if row is not None and requester in (None, row["requester"]) else None

    async def get_ticket(self, tenant, ticket_id, *, requester):
        return self._reach(ticket_id, requester)

    async def add_comment(self, tenant, ticket_id, comment, tool_call_id=None, *, requester):
        if self._reach(ticket_id, requester) is None:
            return False
        self.comments.append((ticket_id, comment))
        return True

    async def escalate_ticket(self, tenant, ticket_id, reason, *, requester):
        if self._reach(ticket_id, requester) is None:
            return False
        self.escalated.append(ticket_id)
        return True


@pytest.fixture(autouse=True)
def the_operators_roles(monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "mail-runner")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "support=support-approver")


@pytest.fixture
def store():
    fake = _Tickets()
    with ticket_store.overriding(fake):
        yield fake


@pytest.fixture
def notified(monkeypatch):
    sent: list[int] = []

    async def record(ctx, ticket_id, reason):
        sent.append(ticket_id)

    monkeypatch.setattr(support_tools, "_notify_escalation", record)
    return sent


async def test_a_customer_reads_their_own_ticket_and_asks_the_store_as_themselves(store):
    out = await support_tools._check_ticket_status_impl(7, OWNER)

    assert "Cannot log in" in out and "tried a reset" in out
    assert store.asked_as == ["cust-1"]


async def test_another_customer_cannot_read_the_ticket_and_is_told_what_a_missing_number_says(store):
    out = await support_tools._check_ticket_status_impl(7, OTHER)
    missing = await support_tools._check_ticket_status_impl(404, OTHER)

    assert "Cannot log in" not in out and "tried a reset" not in out
    assert out.replace("#7", "#404") == missing == NO_SUCH_TICKET, "a refusal must not tell a person the number exists"


async def test_another_customer_cannot_comment_on_the_ticket(store):
    out = await support_tools._add_ticket_comment_impl(7, "me too", OTHER, "call-1")

    assert store.comments == []
    assert out == "No ticket #7 found to add a comment to."


async def test_another_customer_cannot_escalate_the_ticket_and_the_team_is_not_paged(store, notified):
    out = await support_tools._escalate_to_human_impl(7, "refund", OTHER)

    assert store.escalated == [] and notified == []
    assert out.startswith("No ticket #7 found to escalate")


async def test_the_owner_can_comment_and_escalate(store, notified):
    assert "Added your follow-up to ticket #7" in await support_tools._add_ticket_comment_impl(7, "still broken", OWNER, "call-1")
    assert "escalated to a human agent" in await support_tools._escalate_to_human_impl(7, "needs a refund", OWNER)

    assert store.comments == [(7, "still broken")] and store.escalated == [7] and notified == [7]


@pytest.mark.parametrize("team", [APPROVER, RUNNER], ids=["a support approver", "the mail runner"])
async def test_the_team_reaches_any_requesters_ticket(store, notified, team):
    assert "Cannot log in" in await support_tools._check_ticket_status_impl(7, team)
    assert "Added your follow-up" in await support_tools._add_ticket_comment_impl(7, "we are on it", team, "call-1")
    assert "escalated to a human agent" in await support_tools._escalate_to_human_impl(7, "refund", team)

    assert set(store.asked_as) == {None}, "the team asks for every requester's tickets, by saying so"


async def test_with_no_role_named_nobody_is_the_team(store, monkeypatch):
    """Default-deny: an approver's role means nothing until the operator names it, so the same person is held to their own tickets."""
    monkeypatch.setattr(settings, "system_run_roles", "")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "")

    assert await support_tools._check_ticket_status_impl(7, APPROVER) == "No ticket #7 found."
    assert store.asked_as == ["maya"]


async def test_the_tool_itself_scopes_a_customers_lookup(store):
    out = await support_tools.check_ticket_status.ainvoke({"ticket_id": 7}, config={"configurable": {"ctx": OTHER}})

    assert out == "No ticket #7 found."
