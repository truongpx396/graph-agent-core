"""What a person opening a system run that waits for an approval sees (specs/034, Part 7, docs/CHANNEL_PATTERNS.md 173).

Two things were missing. The steps the run took before it paused were kept (the conversation's open trail, pattern 167) and read by nobody, so the page showed a start card and
"Waiting for your approval" over nothing. And the card named the item by an opaque id, so a person could not tell one mail from another. Held here: the open trail comes back with the
pause and stays for the resume; the mail comes back only for who may read the team's mail (the rule `read_mail` applies), only from the caller's own tenant, as one cleaned line of text."""
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.api.run_card import (
    SENDER_LIMIT,
    SUBJECT_LIMIT,
    mail_of_run,
    one_line,
)
from app.core import metrics
from app.core.config import settings
from app.ports.outbound import mail
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX, metric_value
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.sessions import InMemorySessionStore

TENANT = TEST_CTX["tenant"]
THREAD = "sysrun:abc123"
REF = "m1a2b3"
RECEIVED = datetime(2026, 12, 10, 9, 53, tzinfo=UTC)
STEP = {"call_id": "c1", "tool": "read_mail", "label": "Read the mail", "subject": REF, "tier": "read_only", "subagent": None, "parent_call_id": None,
        "auto_approved": False, "outcome": "ok", "duration_ms": 40, "summary": "Read"}
TRAIL = {"steps": [STEP, {**STEP, "call_id": "c2", "tool": "count_similar_mail", "label": "Count similar mail"}], "worked_ms": 9000, "usage": None}
PAUSE = {"tool_calls": [{"name": "create_ticket", "args": {"subject": "Outage"}, "id": "t1"}], "resumable": True}


def person(*roles: str, tenant: str = TENANT):
    return {**TEST_CTX, "tenant": tenant, "claims": {"roles": list(roles)}}


APPROVER, RUNNER, READER, NOBODY = person("mail-approver"), person("mail-runner"), person("mail-reader"), person()


@pytest.fixture(autouse=True)
def the_operators_roles(monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "mail-runner")
    monkeypatch.setattr(settings, "system_run_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_domains", "support,ops,sales")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "mail-approver")
    monkeypatch.setattr(settings, "shared_session_reader_roles", "mail-reader")


@pytest.fixture
def store():
    fake = InMemoryMailStore()
    fake.seed(TENANT, REF, sender="ann@customer.com", subject="Checkout is down for everyone", received_at=RECEIVED)
    with mail.mail_store.overriding(fake):
        yield fake


@pytest.fixture(autouse=True)
def conversation(monkeypatch):
    sessions = InMemorySessionStore()
    sessions.add(THREAD, tenant=TENANT, principal=TEST_CTX["principal"], domain="support")
    opening = {"index": 0, "role": "system", "text": "Started by the pipeline", "origin": "system_run", "start": {"playbook": "mail-incident-report", "reference": REF, "labels": ["needs_reply"]}}

    async def replay(thread_id, *, limit=None, before=None):
        return [{**opening, "start": dict(opening["start"])}]

    async def paused(thread_id):
        return dict(PAUSE)

    monkeypatch.setattr(chat_router, "get_session_messages", replay)
    monkeypatch.setattr(chat_router, "get_pending_approval", paused)
    with session_store.overriding(sessions):
        yield


def client_for(ctx):
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: ctx
    app.dependency_overrides[deps.get_domain] = lambda: "support"
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def card(ctx):
    async with client_for(ctx) as http:
        response = await http.get(f"/chat/sessions/{THREAD}/messages")
    assert response.status_code == 200
    return response.json()[0]["start"]


async def pause(ctx):
    async with client_for(ctx) as http:
        response = await http.get(f"/chat/sessions/{THREAD}/pending_approval")
    assert response.status_code == 200
    return response.json()


# -- the mail on the card -------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ctx", [APPROVER, RUNNER], ids=["approver", "runner"])
async def test_who_may_read_the_teams_mail_sees_which_mail_a_run_is_about(store, ctx):
    start = await card(ctx)

    assert start["mail"] == {"subject": "Checkout is down for everyone", "sender": "ann@customer.com", "received_at": "2026-12-10T09:53:00Z"}
    assert start["reference"] == REF and start["playbook"] == "mail-incident-report", "the parts the pipeline chose are untouched"


@pytest.mark.parametrize("ctx", [READER, NOBODY], ids=["a reader of the shared conversation", "no role at all"])
async def test_a_reader_or_anyone_else_gets_the_card_without_the_mail(store, ctx):
    start = await card(ctx)

    assert "mail" not in start and start["reference"] == REF


async def test_with_no_role_named_nobody_sees_it(store, monkeypatch):
    monkeypatch.setattr(settings, "system_run_roles", "")
    monkeypatch.setattr(settings, "shared_session_approver_roles", "")

    assert "mail" not in await card(APPROVER)


async def test_another_tenants_message_with_the_same_id_is_never_shown(monkeypatch):
    other = InMemoryMailStore()
    other.seed("another-tenant", REF, sender="eve@evil.io", subject="Not yours")
    with mail.mail_store.overriding(other):
        assert "mail" not in await card(APPROVER)


async def test_an_item_that_is_not_a_stored_message_leaves_the_card_as_it_was():
    with mail.mail_store.overriding(InMemoryMailStore()):
        assert "mail" not in await card(APPROVER)


async def test_a_store_that_cannot_be_read_does_not_stop_the_conversation_opening(store, monkeypatch):
    async def down(tenant, message_id):
        raise ConnectionError("the database is gone")

    monkeypatch.setattr(store, "item", down)

    assert "mail" not in await card(APPROVER)


async def test_what_the_sender_wrote_is_one_short_line_of_text_whatever_it_tried(store):
    store.seed(TENANT, REF, sender="ann@customer.com\n<img src=x>", subject="URGENT\u202e txet desrever\u200b\nSecond line\t" + "x" * 400, received_at=RECEIVED)

    shown = (await card(APPROVER))["mail"]

    assert "\u202e" not in shown["subject"] and "\u200b" not in shown["subject"] and "\n" not in shown["subject"] and "\t" not in shown["subject"]
    assert shown["subject"].startswith("URGENT txet desrever Second line x") and len(shown["subject"]) == SUBJECT_LIMIT and shown["subject"].endswith("…")
    assert "\n" not in shown["sender"] and shown["sender"] == "ann@customer.com <img src=x>", "markup is only ever text: the client does not interpret it"


# -- the steps of a paused run ----------------------------------------------------------------------------------------------------------------------------------


async def test_the_pause_comes_back_with_what_the_run_did_before_it(answer_trail_sink):
    await answer_trail_sink.keep_open(TENANT, THREAD, TRAIL)

    shown = await pause(APPROVER)

    assert [step["tool"] for step in shown["trail"]["steps"]] == ["read_mail", "count_similar_mail"] and shown["trail"]["worked_ms"] == 9000
    assert shown["tool_calls"][0]["name"] == "create_ticket"


async def test_looking_at_a_pause_does_not_use_up_its_steps_so_the_resume_still_adds_to_them(answer_trail_sink):
    await answer_trail_sink.keep_open(TENANT, THREAD, TRAIL)

    await pause(APPROVER)
    again = await pause(APPROVER)

    assert len(again["trail"]["steps"]) == 2
    assert answer_trail_sink.open_trail(TENANT, THREAD) == TRAIL


async def test_a_pause_with_no_kept_steps_is_shown_as_it_was(answer_trail_sink):
    assert (await pause(APPROVER))["trail"] is None


async def test_another_tenants_open_trail_for_the_same_conversation_id_is_never_shown(answer_trail_sink):
    await answer_trail_sink.keep_open("another-tenant", THREAD, TRAIL)

    assert (await pause(APPROVER))["trail"] is None


async def test_steps_left_by_a_cancelled_pause_are_not_attached_to_a_conversation_that_waits_for_nothing(answer_trail_sink, monkeypatch):
    await answer_trail_sink.keep_open(TENANT, THREAD, TRAIL)

    async def not_paused(thread_id):
        return None

    monkeypatch.setattr(chat_router, "get_pending_approval", not_paused)

    async with client_for(APPROVER) as http:
        assert (await http.get(f"/chat/sessions/{THREAD}/pending_approval")).json() is None


async def test_steps_in_a_shape_this_build_cannot_read_are_left_out_and_the_pause_still_shows(answer_trail_sink):
    await answer_trail_sink.keep_open(TENANT, THREAD, {"steps": "not a list"})
    before = metric_value(metrics.agent_answer_trail_failed_total, op="read")

    shown = await pause(APPROVER)

    assert shown["trail"] is None and shown["resumable"] is True
    assert metric_value(metrics.agent_answer_trail_failed_total, op="read") == before + 1


async def test_a_trail_store_that_cannot_be_read_does_not_hide_the_pause(answer_trail_sink):
    answer_trail_sink.fail = ConnectionError("the database is gone")

    shown = await pause(APPROVER)

    assert shown["trail"] is None and shown["tool_calls"]


# -- the cleaning, by itself ----------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  plain   subject  ", "plain subject"),
        ("two\nlines\r\nand\ttabs", "two lines and tabs"),
        ("a\u202eb\u202cc\u200bd\u2066e\ufeff", "abcde"),
        ("line\u2028sep\u2029", "line sep"),
        ("bell\x07 and nul\x00", "bell and nul"),
        ("Ünïcödé ✓ 日本語", "Ünïcödé ✓ 日本語"),
        ("", ""),
    ],
)
def test_one_line_keeps_what_a_person_would_read_and_drops_what_only_a_machine_or_a_forger_would_use(text, expected):
    assert one_line(text, 100) == expected


def test_one_line_cuts_to_the_limit_counting_the_ellipsis():
    cut = one_line("word " * 100, 20)

    assert len(cut) <= 20 and cut.endswith("…") and not cut.endswith(" …")
    assert one_line("a" * SENDER_LIMIT, SENDER_LIMIT) == "a" * SENDER_LIMIT, "exactly the limit is not cut"


async def test_a_reference_that_is_not_shaped_like_one_never_reaches_the_store(store, monkeypatch):
    asked = []

    async def spy(tenant, message_id):
        asked.append(message_id)

    monkeypatch.setattr(store, "item", spy)

    assert await mail_of_run(APPROVER, "support", "../etc/passwd; DROP TABLE") is None
    assert asked == []
