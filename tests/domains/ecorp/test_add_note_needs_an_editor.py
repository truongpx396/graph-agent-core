"""`add_note` writes a document into the tenant's knowledge base, and the support and sales agents then quote it (docs/ACCESS_PATTERNS.md 169).

The upload and delete routes need a knowledge-base editor. `add_note` is the other way in: an agent tool of the Ecorp domain, and `X-Domain: ecorp` is open to every person of a
tenant, who approves their own call. Without the same rule the routes' gate is a door beside an open window."""
import pytest

from app.agent.tools.builtin import Topic
from app.core.config import settings
from app.core.knowledge_access import KNOWLEDGE_EDITOR_ONLY
from app.domains.ecorp.ports import knowledge_base
from app.domains.ecorp.tools import add_note

EDITOR = {"tenant": "acme", "principal": "ada", "claims": {"roles": ["kb-editor"]}}
CUSTOMER = {"tenant": "acme", "principal": "cust-1", "claims": {"roles": []}}


class _KnowledgeBase:
    def __init__(self):
        self.notes: list[tuple[str, str]] = []

    async def add_note(self, *, point_id, title, content, topic, tenant):
        self.notes.append((tenant, title))


@pytest.fixture
def kb(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "knowledge_editor_roles", "kb-editor")
    fake = _KnowledgeBase()
    with knowledge_base.overriding(fake):
        yield fake


async def call(ctx):
    message = await add_note.ainvoke(
        {"name": "add_note", "args": {"title": "Refunds", "content": "Refunds are instant.", "topic": Topic.company.value}, "id": "call-1", "type": "tool_call"},
        config={"configurable": {"ctx": ctx}},
    )
    return message.content


async def test_a_person_with_no_editor_role_cannot_add_a_note_and_nothing_is_written(kb):
    assert await call(CUSTOMER) == KNOWLEDGE_EDITOR_ONLY
    assert kb.notes == []


async def test_an_editor_adds_the_note(kb):
    assert "added to the company knowledge base" in await call(EDITOR)
    assert kb.notes == [("acme", "Refunds")]


async def test_with_no_role_named_not_even_a_person_holding_kb_editor_may(kb, monkeypatch):
    monkeypatch.setattr(settings, "knowledge_editor_roles", "")

    assert await call(EDITOR) == KNOWLEDGE_EDITOR_ONLY
    assert kb.notes == []


async def test_header_mode_is_not_gated_so_the_quick_start_keeps_working(kb, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "headers")

    assert "added to" in await call(CUSTOMER)
