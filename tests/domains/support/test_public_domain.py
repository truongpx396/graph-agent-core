"""`support-public`, the assistant a customer talks to (docs/ACCESS_PATTERNS.md 172, specs/036).

It is built by exclusion, so the tests pin what it does not have as firmly as what it does: the tool list is golden (a new tool is a deliberate edit of this file), none of the
tools reaches outside or costs the operator, the ticket it opens is the customer's own row and rings nobody, and a customer who opens too many is told so."""
import re
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.domains.registry import DOMAINS
from app.domains.support import public_tools
from app.domains.support.ports import ticket_store
from app.ports.outbound.notify import team_channel
from tests.fakes.team_channel import RecordingTeamChannel

CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": []}}
MANIFEST, PLUGIN = DOMAINS["support-public"]

GOLDEN_TOOLS = {
    "skill_search": "read_only",
    "use_skill": "read_only",
    "search_docs": "read_only",
    "ask_clarification": "read_only",
    "check_ticket_status": "read_only",
    "list_my_tickets": "read_only",
    "open_ticket": "mutating",
    "add_ticket_comment": "mutating",
}


def test_the_tools_are_exactly_these_and_each_declares_a_tier():
    """A reviewed list: adding a tool here is a decision about what a customer's approval may do. Read pattern 172 before changing it."""
    assert {t.name: PLUGIN.tool_capabilities()[t.name] for t in PLUGIN.tools()} == GOLDEN_TOOLS
    assert set(MANIFEST.allowed_tools) == set(GOLDEN_TOOLS)


def test_no_tool_reaches_outside_the_deployment_or_notifies_the_team():
    assert not [name for name, tier in PLUGIN.tool_capabilities().items() if tier == "outward"]
    team_only = {"create_ticket", "escalate_to_human", "list_team_tickets", "fetch_external_reference", "web_search", "run_subagent", "read_mail", "count_similar_mail",
                 "run_command_in_sandbox", "run_python_in_sandbox", "read_sandbox_file", "write_sandbox_file", "remember", "add_note", "query_employees"}
    assert not team_only & {t.name for t in PLUGIN.tools()}


def test_it_is_for_customers_and_nothing_is_auto_approvable():
    assert MANIFEST.audience == "public" and MANIFEST.auto_approvable == ()
    assert MANIFEST.knowledge_scope().include_untagged is False


def test_the_prompt_names_only_tools_it_has():
    """A tool named in the prompt that the domain lacks is one the model will try to call (and a team tool is a leak of how the team works)."""
    every_tool = {t.name for _, plugin in DOMAINS.values() for t in plugin.tools()}
    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", MANIFEST.system_prompt)) & every_tool

    assert named <= set(GOLDEN_TOOLS), sorted(named - set(GOLDEN_TOOLS))


def test_its_skill_is_its_own_and_the_team_does_not_see_it():
    from app.agent.tools.skill_catalog import load_skills

    skills = load_skills()

    assert skills["public-support-help"].domains == ("support-public",)
    assert all("support-public" not in (record.domains or ()) for name, record in skills.items() if name != "public-support-help")


class _Tickets:
    def __init__(self, ages_in_hours: list[float] = ()):
        now = datetime.now(UTC)
        self.rows = [{"id": 100 + i, "status": "open", "priority": "normal", "subject": "s", "created_at": now - timedelta(hours=h)} for i, h in enumerate(ages_in_hours)]
        self.created: list[dict] = []

    async def create_ticket(self, tenant, requester, subject, description, priority, tool_call_id=None, escalation_reason=None):
        self.created.append({"tenant": tenant, "requester": requester, "subject": subject, "priority": priority, "escalation_reason": escalation_reason, "tool_call_id": tool_call_id})
        return 7

    async def list_tickets_for_requester(self, tenant, requester, limit=10):
        return self.rows[:limit]


@pytest.fixture
def channel():
    fake = RecordingTeamChannel()
    with team_channel.overriding(fake):
        yield fake


async def test_a_ticket_is_the_customers_own_row_at_normal_priority_and_rings_nobody(channel):
    tickets = _Tickets()
    with ticket_store.overriding(tickets):
        out = await public_tools._open_ticket_impl("REFUND: charged twice", "My card was charged twice.", CUSTOMER, "call-1")

    assert out == "Ticket #7 opened (normal priority): REFUND: charged twice"
    assert tickets.created == [{"tenant": "acme", "requester": "cust-1", "subject": "REFUND: charged twice", "priority": "normal", "escalation_reason": None, "tool_call_id": "call-1"}]
    assert channel.posted == [], "a customer must not be able to make the operator's channel ring"


async def test_a_customer_who_has_used_their_share_today_is_told_so_and_nothing_is_written(monkeypatch, channel):
    monkeypatch.setattr(settings, "public_tickets_per_day", 3)
    tickets = _Tickets([1, 2, 3])
    with ticket_store.overriding(tickets):
        out = await public_tools._open_ticket_impl("s", "d", CUSTOMER, "call-1")

    assert out == public_tools.TOO_MANY_TICKETS and tickets.created == []


async def test_tickets_older_than_a_day_do_not_count(monkeypatch):
    monkeypatch.setattr(settings, "public_tickets_per_day", 3)
    tickets = _Tickets([1, 2, 30])
    with ticket_store.overriding(tickets):
        out = await public_tools._open_ticket_impl("s", "d", CUSTOMER, "call-1")

    assert out.startswith("Ticket #7 opened") and len(tickets.created) == 1


async def test_a_limit_of_zero_turns_the_tool_off(monkeypatch):
    monkeypatch.setattr(settings, "public_tickets_per_day", 0)
    tickets = _Tickets()
    with ticket_store.overriding(tickets):
        assert await public_tools._open_ticket_impl("s", "d", CUSTOMER, "call-1") == public_tools.TOO_MANY_TICKETS

    assert tickets.created == []


@pytest.mark.parametrize("field", ["subject", "description"])
def test_a_blank_field_is_refused_by_the_schema(field):
    args = {"subject": "s", "description": "d", field: "   "}

    with pytest.raises(ValueError, match="must not be empty"):
        public_tools.OpenTicketArgs(**args, tool_call_id="c")


def test_the_subject_and_description_are_bounded():
    with pytest.raises(ValueError):
        public_tools.OpenTicketArgs(subject="s" * 201, description="d", tool_call_id="c")
    with pytest.raises(ValueError):
        public_tools.OpenTicketArgs(subject="s", description="d" * 4001, tool_call_id="c")


def test_the_model_cannot_set_a_priority_or_an_escalation():
    assert set(public_tools.OpenTicketArgs.model_fields) == {"subject", "description", "tool_call_id"}
