"""`/v1/unanswered-questions` over HTTP: an editor's list and nobody else's, what a question never carries, and settling one (RETRIEVAL_AND_MODEL_PATTERNS.md 222)."""
import pytest
from fastapi.testclient import TestClient

from app.adapters.inbound.api.deps import get_ctx
from app.adapters.inbound.api.main import app
from app.core.config import settings
from app.core.unanswered import question_key

URL = "/v1/unanswered-questions"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "identity")
    monkeypatch.setattr(settings, "knowledge_editor_roles", "kb-editor")
    monkeypatch.setattr(settings, "unanswered_question_domains", "support,sales")
    yield TestClient(app)
    app.dependency_overrides.clear()


def _as(*roles, tenant="acme"):
    app.dependency_overrides[get_ctx] = lambda: {"tenant": tenant, "principal": "kim", "claims": {"roles": list(roles)}}


async def _ask(store, question, thread, tenant="acme", domain="support", principal="ana"):
    await store.record(
        tenant=tenant, principal=principal, domain=domain, thread_id=thread, message_id="m1", question=question, key=question_key(question), searched_for=None, reason="nothing_found", keep_days=90
    )


async def test_an_editor_reads_the_questions_most_asked_first_and_never_who_asked(client, unanswered_sink):
    await _ask(unanswered_sink, "Can I export invoices?", "secret-thread-1")
    await _ask(unanswered_sink, "What is the refund policy?", "secret-thread-2")
    await _ask(unanswered_sink, "refund policy?", "secret-thread-3", principal="lee")
    await _ask(unanswered_sink, "Another company's question", "secret-thread-4", tenant="globex")
    await _ask(unanswered_sink, "A question of a domain that is not named", "secret-thread-5", domain="ecorp")
    _as("kb-editor")

    answer = client.get(URL)

    body = answer.json()
    assert body["can_read"] is True
    assert [(q["question"], q["times"], q["people"]) for q in body["questions"]] == [("refund policy?", 2, 2), ("Can I export invoices?", 1, 1)]
    assert "secret-thread" not in answer.text and "ana" not in answer.text and "lee" not in answer.text


async def test_anyone_else_is_told_there_is_no_list_for_them_and_may_settle_nothing(client, unanswered_sink):
    await _ask(unanswered_sink, "What is the refund policy?", "t1")
    _as("team-reader")

    assert client.get(URL).json() == {"can_read": False, "questions": []}
    assert client.post(f"{URL}/settle", json={"domain": "support", "keys": ["policy refund"], "until": "2099-01-01T00:00:00Z"}).status_code == 403
    assert not any(row["settled"] for row in unanswered_sink.rows.values())


async def test_a_settled_question_leaves_the_list_can_be_put_back_and_returns_when_asked_again(client, unanswered_sink):
    await _ask(unanswered_sink, "What is the refund policy?", "t1")
    _as("kb-editor")
    [question] = client.get(URL).json()["questions"]
    settle = {"domain": question["domain"], "keys": question["keys"], "until": question["last_asked"]}

    assert client.post(f"{URL}/settle", json=settle).json() == {"changed": 1}
    assert client.get(URL).json()["questions"] == []
    assert client.post(f"{URL}/settle", json={**settle, "settled": False}).json() == {"changed": 1}
    assert client.post(f"{URL}/settle", json=settle).json() == {"changed": 1}

    await _ask(unanswered_sink, "the refund policy", "t2")
    assert client.post(f"{URL}/settle", json=settle).json() == {"changed": 0}, "one asked after the list was read is not settled with it"
    assert [(q["question"], q["times"]) for q in client.get(URL).json()["questions"]] == [("the refund policy", 1)]


def test_a_domain_whose_questions_are_not_kept_cannot_be_settled(client):
    _as("kb-editor")

    assert client.post(f"{URL}/settle", json={"domain": "ecorp", "keys": ["x"], "until": "2099-01-01T00:00:00Z"}).status_code == 403
