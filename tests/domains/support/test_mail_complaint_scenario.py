"""The second complaint about one problem, through the real support graph (specs/033, playbook `mail-customer-complaint`).

The defect this holds: the playbook looked for "a ticket already open for this problem" with `list_my_tickets`, which lists by the CALLER's identity. A run reads as the service account and its
write runs as the approver who answered (a resumed tool runs as whoever answered), so a ticket an earlier mail run opened is never the service account's: the lookup found nothing and every
report of one problem became a new ticket. The playbook now sends the specialist to `list_team_tickets`, the team's view across requesters.

The MODEL is scripted here (it makes the calls the playbook asks for), so this shows the machinery and the defect, not that a real model follows the playbook.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from app.agent.graph.build import GraphDeps
from app.agent.tools import run_subagent as run_subagent_module
from app.core.config import settings
from app.core.system_runs import first_message
from app.domains.support.domain import SUPPORT_DOMAIN_PLUGIN, SUPPORT_MANIFEST
from app.domains.support.ports import ticket_store
from app.ports.outbound import mail
from tests.agent.fakes import call, queue_llm, scripted_llm
from tests.ecorp import build_graph
from tests.fakes.mail import InMemoryMailStore

REF = "19a0b1c2d3e4f5a6"
RUNNER = {"tenant": "ecorp", "principal": "mail-runner", "claims": {"roles": ["mail-runner"]}}
APPROVER = {"tenant": "ecorp", "principal": "maya", "claims": {"roles": ["support-approver"]}}


class _Tickets:
    """Tickets as the real store keeps them: the requester is whoever's identity wrote the row. The earlier mail run's ticket was approved, so it is MAYA's, not the runner's."""

    def __init__(self):
        self.rows = [{"id": 7, "requester": "maya", "status": "open", "priority": "high", "subject": "Checkout declines cards since this morning", "created_at": "2026-12-07T08:00:00+00:00"}]
        self.comments: list[tuple[int, str]] = []
        self.created: list[str] = []

    async def list_tickets_for_requester(self, tenant, requester, limit=10):
        return [r for r in self.rows if r["requester"] == requester][:limit]

    async def list_team_tickets(self, tenant, limit=25):
        return list(self.rows)[:limit]

    async def get_ticket(self, tenant, ticket_id, *, requester):
        return next((r for r in self.rows if r["id"] == ticket_id and requester in (None, r["requester"])), None)

    async def create_ticket(self, tenant, requester, subject, description, priority, tool_call_id=None, escalation_reason=None):
        self.created.append(subject)
        return 99

    async def add_comment(self, tenant, ticket_id, comment, tool_call_id=None, *, requester):
        if not any(r["id"] == ticket_id and requester in (None, r["requester"]) for r in self.rows):
            return False
        self.comments.append((ticket_id, comment))
        return True


@pytest.fixture(autouse=True)
def the_operators_roles(monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "mail-runner")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "support=support-approver")


@pytest.fixture
def world(monkeypatch):
    tickets, mails = _Tickets(), InMemoryMailStore()
    mails.seed("ecorp", REF, sender="lee@shop.example", subject="Cards are declined", body="Customers' cards are declined at checkout since this morning.", category="complaint")

    def answer(messages):
        """Stateless, because the specialist's graph is cached per (domain, name) and both parallel runs share its model: look the ticket up, then answer from the result."""
        if any(m.type == "tool" for m in messages):
            return AIMessage(content="Ticket #7 (checkout declines cards) already tracks this problem; the knowledge base has nothing on it.")
        return call("list_team_tickets", {}, "n1")

    def make_nested_llm(tools, model=None):
        return scripted_llm(answer)

    monkeypatch.setattr(run_subagent_module, "make_llm", make_nested_llm)
    monkeypatch.setattr(run_subagent_module, "_subagent_graph_cache", {})
    with mail.mail_store.overriding(mails), ticket_store.overriding(tickets):
        yield {"tickets": tickets, "mails": mails}


def script():
    return queue_llm(
        call("skill_search", {"query": "mail-customer-complaint"}, "c0"),
        call("use_skill", {"name": "mail-customer-complaint"}, "c1"),
        call("read_mail", {"ref": REF}, "c2"),
        call("count_similar_mail", {"ref": REF}, "c3"),
        AIMessage(
            content="",
            tool_calls=[
                {"name": "run_subagent", "args": {"subagent_name": "ticket-researcher", "task": "Does the knowledge base explain card declines at checkout?"}, "id": "c4"},
                {"name": "run_subagent", "args": {"subagent_name": "ticket-researcher", "task": "Is a problem about card declines at checkout already tracked by the team? Use list_team_tickets."}, "id": "c5"},
            ],
        ),
        call("add_ticket_comment", {"ticket_id": 7, "comment": f"Another customer reports the same (mail {REF})."}, "c6"),
        AIMessage(content="Same problem as ticket #7: added a comment instead of opening a second ticket. Draft reply: thanks, we are on it."),
    )


def graph(llm):
    return build_graph(GraphDeps(llm=llm), manifest=SUPPORT_MANIFEST, domain=SUPPORT_DOMAIN_PLUGIN)


def config(ctx, thread="sysrun:complaint"):
    return {"configurable": {"thread_id": thread, "ctx": ctx}, "recursion_limit": 60}


async def test_the_old_lookup_finds_nothing_for_the_runner_and_the_new_one_finds_the_approvers_ticket(world):
    """The regression, at the store: the runner's own tickets are none; the team's include the one an approver's answer wrote."""
    assert await world["tickets"].list_tickets_for_requester("ecorp", "mail-runner") == []
    assert [t["id"] for t in await world["tickets"].list_team_tickets("ecorp")] == [7]


async def test_a_second_complaint_about_a_tracked_problem_comments_on_the_ticket_and_opens_no_second_one(world):
    g = graph(script())
    cfg = config(RUNNER)

    await g.ainvoke({"messages": [HumanMessage(content=first_message("mail-customer-complaint", REF, ()))]}, config=cfg)

    state = await g.aget_state(cfg)
    results = {m.name: m.content for m in state.values["messages"] if m.type == "tool" and m.name != "run_subagent"}
    assert "Cards are declined" in results["read_mail"]
    specialist_answers = [m.content for m in state.values["messages"] if m.type == "tool" and m.name == "run_subagent"]
    assert len(specialist_answers) == 2 and all("#7" in a for a in specialist_answers), "the specialists, running as the runner, saw the ticket the approver's answer wrote"
    pause = next(i for t in state.tasks for i in t.interrupts).value["tool_calls"]
    assert [c["name"] for c in pause] == ["add_ticket_comment"], "only the comment is asked of an approver, and no create_ticket"
    assert world["tickets"].comments == [] and world["tickets"].created == []

    await g.ainvoke(Command(resume=True), config=config(APPROVER))

    assert [c[0] for c in world["tickets"].comments] == [7] and world["tickets"].created == []
