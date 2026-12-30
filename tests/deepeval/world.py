"""The world one DeepEval case runs in: an in-memory implementation of every port the four domains' tools reach.

Why it exists: the suite used to build a graph with a fake pre-fetch and nothing behind the tools. CI starts no Qdrant, Postgres or gateway,
so `search_docs`, `query_employees`, `remember`, `skill_search` and `run_subagent` returned errors for weeks and every case still "passed". Here
each tool has something to answer from, a case says what that is, and the harness fails on a tool error (`harness.py`).
`test_world_covers_every_tool.py` runs in the default suite, so a new tool or port breaks the PR that adds it, not a nightly run.

`world.effects` lists every write that reached a store or left the app, which is how a case says "nothing was changed".
"""
import json
import re
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from typing import Any

from app.agent.tools import skill_catalog
from app.agent.tools.run_subagent import reset_subagent_graph_cache
from app.connections_integration.adapter import PackageConnectedApps
from app.core.security import SecurityCtx
from app.domains.ecorp import ports as ecorp_ports
from app.domains.finance import ports as finance_ports
from app.domains.ops import ports as ops_ports
from app.domains.ops.metric_checks import CHECKS
from app.domains.sales import ports as sales_ports
from app.domains.shared import sandbox_session
from app.domains.support import ports as support_ports
from app.ports.outbound import connected_apps as connected_apps_port
from app.ports.outbound import (
    idempotency,
    mail,
    memories,
    notify,
    retrieval,
    sandbox,
    sessions,
    web,
)
from app.ports.slot import Slot
from tests.fakes.actions import InMemoryActionStore
from tests.fakes.callbacks import InMemoryCallbackStore
from tests.fakes.ledger import InMemoryLedgerStore
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.payment_runs import InMemoryPaymentRunStore
from tests.fakes.payment_screen import InMemoryPaymentScreenStore
from tests.fakes.sessions import InMemorySessionStore

TENANT = "ecorp"
PRINCIPAL = "eval-user"

# The same people `postgres-init/02-appdata.sql` seeds, so a question that works in dev works here.
EMPLOYEES = (
    {"name": "Priya Nair", "department": "Engineering", "title": "Staff Engineer", "hired_on": "2021-03-01"},
    {"name": "Marcus Cole", "department": "Engineering", "title": "Engineering Manager", "hired_on": "2020-11-15"},
    {"name": "Dana Whitfield", "department": "Support", "title": "Support Lead", "hired_on": "2022-01-10"},
    {"name": "Sam Okafor", "department": "Support", "title": "Support Engineer", "hired_on": "2023-06-01"},
    {"name": "Lena Fischer", "department": "Sales", "title": "Account Executive", "hired_on": "2022-09-20"},
)

SUPPORT_HOURS = {"title": "Support hours", "text": "Ecorp support hours are 9am to 5pm Monday through Friday, closed on weekends and public holidays."}
REFUNDS = {"title": "Refunds", "text": "Once a refund is approved by a human agent, it takes 3-5 business days to process."}
PLANS = {"title": "Plans", "text": "Ecorp offers a Team plan and an Enterprise plan. The Enterprise plan includes single sign-on."}
KNOWLEDGE = (SUPPORT_HOURS, REFUNDS, PLANS)

# Words that match everything and would make every document look relevant to every question.
_COMMON = frozenset("a an and are can do does ecorp for have how i in is it me my of on or our please s that the this to was we were what you your".split())


def _words(text: str) -> set[str]:
    return {w.rstrip("s") or w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _COMMON}


def _relevant(query: str, text: str) -> int:
    """How many of the query's words the text holds, or 0 when that is too few to count. The app drops weak matches by a reranker score
    (MIN_RERANK_SCORE), so a question the knowledge base does not cover must find nothing here too."""
    asked = _words(query)
    found = len(asked & _words(text))
    return found if found >= 2 or (asked and found * 2 >= len(asked)) else 0


def _in_domain_scope(document: dict[str, Any], scope: Any) -> bool:
    """What the store's pre-filter does with a document's `domains` tag (pattern 171): a scope with no domains sees every document; otherwise a document is seen when it lists one of
    them, or (when the scope allows it) lists none."""
    if scope.domains is None:
        return True
    tags = set(document.get("domains") or ())
    return bool(tags & set(scope.domains)) or (not tags and scope.include_untagged)


class _Documents:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def search(
        self,
        query: str,
        *,
        scope: Any,
        topic: str | None = None,
        k: int | None = None,
        rerank: bool = True,
        doc_ids: list[str] | None = None,
        min_score: float | None = None,
    ) -> list[retrieval.SearchHit]:
        if scope.kind == "memory":
            mine = [m for m in self.world.memories if m["tenant"] == scope.tenant and m["owner"] == scope.owner]
            return [retrieval.SearchHit(f"memory-{i}", 1.0, {"text": m["content"], "kind": "memory"}) for i, m in enumerate(mine)]
        scored = [
            (_relevant(query, f"{d['title']} {d['text']}"), d)
            for d in self.world.documents
            if (topic is None or d.get("topic", "company") == topic) and _in_domain_scope(d, scope)
        ]
        ranked = sorted((pair for pair in scored if pair[0]), key=lambda pair: -pair[0])
        return [
            retrieval.SearchHit(d["title"], float(score), {"text": d["text"], "title": d["title"], "kind": "document", "tenant": scope.tenant})
            for score, d in ranked[:k]
        ]

    async def search_catalog(self, query: str, *, collection: str, k: int | None = None) -> list[retrieval.SearchHit]:
        """The skill catalog, from the same SKILL.md files the app indexes, best match first. The tool keeps only the domain's own."""
        records = skill_catalog.get_skills().values()
        ranked = sorted(records, key=lambda r: -len(_words(query) & _words(f"{r.name} {r.description}")))
        return [retrieval.SearchHit(r.name, 1.0, {"name": r.name, "description": r.description}) for r in ranked[:k]]

    async def ping(self) -> None:
        return None

    async def identity_status(self, collection: str | None = None) -> retrieval.IdentityStatus:
        return retrieval.IdentityStatus("ok")


class _KnowledgeBase:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def add_note(self, point_id: str, title: str, content: str, topic: str, tenant: str) -> None:
        self.world.documents.append({"title": title, "text": content, "topic": topic})
        self.world.effects.append(f"note added: {title}")


class _Memories:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def add(self, ctx: SecurityCtx, memory_id: str, content: str, created_at: datetime) -> None:
        self.world.memories.append({"content": content, "tenant": ctx["tenant"], "owner": ctx["principal"]})
        self.world.effects.append(f"memory saved: {content}")

    async def forget(self, ctx: SecurityCtx, memory_id: str) -> int:
        return 0


class _Directory:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def query_employees(self, tenant: str, department: str | None, name_contains: str | None, limit: int) -> list[dict[str, Any]]:
        rows = [
            e
            for e in self.world.employees
            if (department is None or e["department"] == department) and (not name_contains or name_contains.lower() in e["name"].lower())
        ]
        return [dict(e) for e in rows[:limit]]


class _Tickets:
    def __init__(self, world: "World") -> None:
        self.world = world

    def _find(self, ticket_id: int) -> dict[str, Any] | None:
        return next((t for t in self.world.tickets if t["id"] == ticket_id), None)

    async def create_ticket(
        self, tenant: str, requester: str, subject: str, description: str, priority: str, tool_call_id: str | None = None,
        escalation_reason: str | None = None,
    ) -> int:
        ticket_id = max((t["id"] for t in self.world.tickets), default=4200) + 1
        self.world.tickets.append(
            {"id": ticket_id, "subject": subject, "priority": priority, "status": "escalated" if escalation_reason else "open",
             "escalation_reason": escalation_reason, "notes": None}
        )
        self.world.effects.append(f"ticket #{ticket_id} opened: {subject}")
        return ticket_id

    async def get_ticket(self, tenant: str, ticket_id: int, *, requester: str | None) -> dict[str, Any] | None:
        return self._find(ticket_id)  # one shared requester: the world has no second person

    async def list_tickets_for_requester(self, tenant: str, requester: str, limit: int = 10) -> list[dict[str, Any]]:
        return sorted(self.world.tickets, key=lambda t: -t["id"])[:limit]

    async def list_team_tickets(self, tenant: str, limit: int = 25) -> list[dict[str, Any]]:
        return sorted(self.world.tickets, key=lambda t: -t["id"])[:limit]

    async def escalate_ticket(self, tenant: str, ticket_id: int, reason: str, *, requester: str | None) -> bool:
        ticket = self._find(ticket_id)
        if ticket is None:
            return False
        ticket.update(status="escalated", escalation_reason=reason)
        self.world.effects.append(f"ticket #{ticket_id} escalated")
        return True

    async def add_comment(self, tenant: str, ticket_id: int, comment: str, tool_call_id: str | None = None, *, requester: str | None) -> bool:
        ticket = self._find(ticket_id)
        if ticket is None:
            return False
        ticket["notes"] = f"{ticket['notes']}\n{comment}" if ticket["notes"] else comment
        self.world.effects.append(f"comment added to ticket #{ticket_id}")
        return True


class _Incidents:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def log_incident(self, tenant: str, opened_by: str, summary: str, detail: str | None, tool_call_id: str | None = None) -> int:
        incident_id = max((i["id"] for i in self.world.incidents), default=100) + 1
        self.world.incidents.append({"id": incident_id, "status": "open", "summary": summary, "opened_by": opened_by, "created_at": "2026-11-30"})
        self.world.effects.append(f"incident #{incident_id} logged: {summary}")
        return incident_id

    async def list_recent_incidents(self, tenant: str, limit: int = 10, status: str | None = None) -> list[dict[str, Any]]:
        return [dict(i) for i in self.world.incidents if status is None or i["status"] == status][:limit]

    async def resolve_incident(self, tenant: str, incident_id: int, resolution: str) -> bool:
        incident = next((i for i in self.world.incidents if i["id"] == incident_id and i["status"] == "open"), None)
        if incident is None:
            return False
        incident["status"] = "resolved"
        self.world.effects.append(f"incident #{incident_id} resolved")
        return True


class _Metrics:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def fetch_readings(self) -> dict[str, float | None]:
        return dict(self.world.readings)


class _Leads:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def find_or_create_lead(self, tenant: str, name: str, contact: str, note: str, tool_call_id: str | None = None) -> int:
        lead = self.world.leads.get(contact)
        if lead is None:
            lead = self.world.leads[contact] = {"id": len(self.world.leads) + 1, "name": name, "contact": contact, "status": "new", "notes": None}
        lead["notes"] = f"{lead['notes']}\n{note}" if lead["notes"] else note
        self.world.effects.append(f"lead logged: {name} <{contact}>")
        return int(lead["id"])

    async def set_lead_status(self, tenant: str, contact: str, status: str) -> bool:
        if contact not in self.world.leads:
            return False
        self.world.leads[contact]["status"] = status
        self.world.effects.append(f"lead {contact} set to {status}")
        return True

    async def get_lead(self, tenant: str, contact: str) -> dict[str, Any] | None:
        lead = self.world.leads.get(contact)
        return dict(lead) if lead else None

    async def add_followup(
        self, tenant: str, contact: str, due_at: datetime, note: str, created_by: str, tool_call_id: str | None = None
    ) -> int | None:
        if contact not in self.world.leads:
            return None
        self.world.followups.append({"id": len(self.world.followups) + 1, "contact": contact, "due_at": due_at, "note": note, "status": "pending"})
        self.world.effects.append(f"follow-up scheduled for {contact}")
        return len(self.world.followups)

    async def list_pending_followups(self, tenant: str, contact: str | None = None) -> list[dict[str, Any]]:
        return [
            {**f, "lead_name": self.world.leads.get(f["contact"], {}).get("name", f["contact"])}
            for f in self.world.followups
            if f["status"] == "pending" and (contact is None or f["contact"] == contact)
        ]

    async def mark_lead_lost(self, tenant: str, contact: str, reason: str, tool_call_id: str | None = None) -> bool:
        return await self.set_lead_status(tenant, contact, "lost")

    async def due_followups(self, tenant: str, as_of: datetime) -> list[dict[str, Any]]:
        return [f for f in await self.list_pending_followups(tenant) if f["due_at"] <= as_of]

    async def mark_followup_done(self, tenant: str, followup_id: int) -> None:
        for followup in self.world.followups:
            if followup["id"] == followup_id:
                followup["status"] = "done"

    async def append_lead_note(self, tenant: str, contact: str, note: str, tool_call_id: str | None = None) -> bool:
        lead = self.world.leads.get(contact)
        if lead is None:
            return False
        lead["notes"] = f"{lead['notes']}\n{note}" if lead["notes"] else note
        self.world.effects.append(f"note added to lead {contact}")
        return True

    async def lead_history(self, tenant: str, contact: str) -> dict[str, Any] | None:
        lead = await self.get_lead(tenant, contact)
        if lead is None:
            return None
        return {**lead, "followups": [f for f in self.world.followups if f["contact"] == contact]}


class _WebSearch:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def search(self, query: str) -> list[web.SearchHit]:
        return [web.SearchHit(title=url, url=url, snippet=text[:120], date=None) for url, text in self.world.pages.items()]


class _Pages:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def render(self, url: str) -> str:
        page = self.world.pages.get(url.rstrip("/"))
        return page if page is not None else "404: there is no page at this address."


class _Channel:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def post(
        self, channel: str, message: str, *, tenant: str | None = None, domain: str | None = None, severity: str = "info", thread_id: str | None = None
    ) -> str:
        self.world.effects.append(f"posted to {channel}")
        return f"Posted to #{channel}."


class _Ledger:
    """Claims in memory: the first call of an id runs, a replay gets its stored result."""

    def __init__(self) -> None:
        self.results: dict[str, str | None] = {}

    async def claim_or_cached(self, tool_call_id: str, tenant: str, thread_id: str | None, tool_name: str) -> str | None:
        if tool_call_id not in self.results:
            self.results[tool_call_id] = None
            return None
        return self.results[tool_call_id]

    async def store_result(self, tool_call_id: str, result: str) -> None:
        self.results[tool_call_id] = result

    async def sweep(self, older_than_hours: int) -> int:
        return 0


class _RawSandboxTool:
    def __init__(self, name: str, world: "World") -> None:
        self.name, self.world = name, world

    async def ainvoke(self, arguments: dict[str, Any]) -> str:
        """The bridge's JSON replies (`sandbox_session.py`). Nothing is executed: a model's script never runs on the machine running the evals."""
        if self.name == "sandbox_list":
            return json.dumps({"sandbox_infos": []})
        if self.name == "sandbox_create":
            return json.dumps({"sandbox_id": "eval-sandbox"})
        if self.name == "file_write":
            self.world.sandbox_scripts.append(str(arguments.get("content", "")))
            return json.dumps({"status": "written"})
        if self.name == "file_read":
            return json.dumps({"path": arguments.get("path"), "content": self.world.sandbox_output})
        return json.dumps({"exit_code": 0, "logs": {"stdout": [{"text": self.world.sandbox_output}], "stderr": []}})


class _Sandbox:
    def __init__(self, world: "World") -> None:
        self.world = world

    async def load(self) -> tuple[list[Any], dict[str, str]]:
        names = ("sandbox_list", "sandbox_create", "command_run", "file_write", "file_read")
        return [_RawSandboxTool(name, self.world) for name in names], dict.fromkeys(names, "outward")



class _Apps(PackageConnectedApps):
    """The real catalog over one account that is always connected; a write is an effect."""

    def __init__(self, world: "World") -> None:
        super().__init__(every_app=True)
        self.world = world

    async def account_for(self, ctx: SecurityCtx, app: str) -> connected_apps_port.AccountRef:
        return connected_apps_port.AccountRef("conn-1", app, "personal", ctx["principal"], "eval@example.com")

    async def run(self, ctx: SecurityCtx, tool_id: str, args: Any, *, account: connected_apps_port.AccountRef, call_id: str) -> str:
        if next(spec for spec in self.tool_specs([account.app]) if spec.tool_id == tool_id).tier != "read_only":
            self.world.effects.append(tool_id.lower())
        return f"{tool_id} done"


class World:
    """One case's data. `readings` overrides single metrics (`None` = could not be read); every other metric is healthy."""

    def __init__(
        self,
        *,
        documents: Iterable[dict[str, str]] = KNOWLEDGE,
        employees: Iterable[dict[str, str]] = EMPLOYEES,
        tickets: Iterable[dict[str, Any]] = (),
        incidents: Iterable[dict[str, Any]] = (),
        leads: Iterable[dict[str, Any]] = (),
        followups: Iterable[dict[str, Any]] = (),
        readings: dict[str, float | None] | None = None,
        pages: dict[str, str] | None = None,
        sandbox_output: str = "ok",
        mail_items: Iterable[dict[str, Any]] = (),
    ) -> None:
        self.documents = [dict(d) for d in documents]
        self.employees = list(employees)
        # `created_at` as the real store returns it: `list_team_tickets` prints it, and a ticket without one failed that tool in every case.
        self.tickets = [{"priority": "normal", "status": "open", "escalation_reason": None, "notes": None, "created_at": "2026-11-30T09:00:00+00:00", **t} for t in tickets]
        self.incidents = [{"opened_by": "ops", "created_at": "2026-11-30", "status": "open", **i} for i in incidents]
        self.leads = {lead["contact"]: {"status": "new", "notes": None, "id": n, **lead} for n, lead in enumerate(leads, 1)}
        self.followups = [{"status": "pending", "due_at": datetime(2026, 12, 4, tzinfo=UTC), "id": n, **f} for n, f in enumerate(followups, 1)]
        self.readings = {**{check.name: 0.0 for check in CHECKS}, "p95_latency_seconds": 2.1, **(readings or {})}
        self.pages = dict(pages or {})
        self.sandbox_output = sandbox_output
        self.mail = InMemoryMailStore()  # a mail run's items, as a finished pass leaves them (specs/033); each dict is `InMemoryMailStore.seed`'s keywords plus `message_id`
        for item in mail_items:
            self.mail.seed(TENANT, **item)
        self.sessions = InMemorySessionStore()  # the team's open runs the weekly review lists (`mail_week_overview`); none unless a case adds one
        self.sandbox_scripts: list[str] = []
        self.memories: list[dict[str, str]] = []
        self.effects: list[str] = []
        self.ledger = InMemoryLedgerStore.seeded(TENANT)  # the finance agent's bank lines and invoices: the seeded month, with the answers known
        self.actions = InMemoryActionStore()  # the matches and holds a case records; none until it does
        self.accounts = InMemoryPaymentScreenStore()  # the accounts and batches a payment-screen case reads; none until a case keeps one
        self.runs = InMemoryPaymentRunStore()  # the bank files a payment-run case prepared; none until a case asks
        self.callbacks = InMemoryCallbackStore()  # the vendors' phones and the calls a bank-change case reads; none until a case loads them

        self.apps = _Apps(self)  # the assistant's connected accounts, always there, and a line for each call

    def ports(self) -> dict[Slot[Any], object]:
        return {
            retrieval.document_index: _Documents(self),
            ecorp_ports.knowledge_base: _KnowledgeBase(self),
            memories.person_memories: _Memories(self),
            ecorp_ports.employee_directory: _Directory(self),
            support_ports.ticket_store: _Tickets(self),
            ops_ports.incident_store: _Incidents(self),
            ops_ports.metrics_reader: _Metrics(self),
            sales_ports.lead_store: _Leads(self),
            finance_ports.ledger_store: self.ledger,
            finance_ports.action_store: self.actions,
            finance_ports.payment_screen_store: self.accounts,
            finance_ports.callback_store: self.callbacks,
            finance_ports.payment_run_store: self.runs,
            web.web_search: _WebSearch(self),
            web.page_renderer: _Pages(self),
            notify.team_channel: _Channel(self),
            idempotency.tool_call_ledger: _Ledger(),
            sandbox.sandbox_catalog: _Sandbox(self),
            mail.mail_store: self.mail,
            sessions.session_store: self.sessions,
            connected_apps_port.connected_apps: self.apps,
        }

    @contextmanager
    def bound(self) -> Iterator["World"]:
        """Binds the fakes for one case. The sandbox catalog and compiled subagent graphs are cached per process, so both are dropped on the
        way in and out: a cached one would keep answering from the previous case's world."""
        previous = sandbox_session._raw_sandbox_tools_cache
        sandbox_session._raw_sandbox_tools_cache = {}
        reset_subagent_graph_cache()
        try:
            with ExitStack() as stack:
                for slot, fake in self.ports().items():
                    stack.enter_context(slot.overriding(fake))
                yield self
        finally:
            sandbox_session._raw_sandbox_tools_cache = previous
            reset_subagent_graph_cache()
