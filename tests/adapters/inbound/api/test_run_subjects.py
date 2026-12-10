"""The lists that name a system run say which mail it is about (specs/034, Part 8, docs/CHANNEL_PATTERNS.md 178).

The System runs list and Needs you showed a run by `playbook · mp9a55f457d16755c507d5c61cdd3f7b`, an id nobody can tell one mail from another by. The card of an opened run already
names the mail (173); the lists now do, by the same rule and from the same store, at the moment they are read and nowhere else: only a caller who may work the team's mail in the
run's domain, only the caller's own tenant, one read for the whole list, one cleaned line of the sender's text."""
import httpx
import pytest
from fastapi import FastAPI

from app.adapters.inbound.api import deps
from app.adapters.inbound.api.routers import chat as chat_router
from app.adapters.inbound.api.run_card import SUBJECT_LIMIT, mail_subjects
from app.agent.runtime import inbox
from app.core.config import settings
from app.ports.outbound import mail
from app.ports.outbound.sessions import session_store
from tests.conftest import TEST_CTX
from tests.fakes.mail import InMemoryMailStore
from tests.fakes.sessions import InMemorySessionStore

TENANT = TEST_CTX["tenant"]
THREAD = "sysrun:abc123"
REF = "m1a2b3"
TITLE = f"mail-incident-report · {REF}"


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
    fake.seed(TENANT, REF, subject="Checkout is down for everyone")
    with mail.mail_store.overriding(fake):
        yield fake


@pytest.fixture
def conversations(monkeypatch):
    sessions = InMemorySessionStore()
    sessions.add(THREAD, tenant=TENANT, principal=TEST_CTX["principal"], domain="support", title=TITLE)
    sessions.add("chat-1", tenant=TENANT, principal=TEST_CTX["principal"], domain="support", title="mail-incident-report · typed by a person")
    sessions.rows[THREAD]["approval_waiting"] = True

    async def paused(thread_id):
        return {"approval_id": "a1", "items": [], "resumable": True} if thread_id == THREAD else None

    monkeypatch.setattr(inbox, "get_pending_approval", paused)
    with session_store.overriding(sessions):
        yield sessions


def client_for(ctx):
    app = FastAPI()
    app.include_router(chat_router.router)
    app.dependency_overrides[deps.get_ctx] = lambda: ctx
    app.dependency_overrides[deps.get_domain] = lambda: "support"
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# -- the helper ---------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ctx", [APPROVER, RUNNER], ids=["approver", "runner"])
async def test_who_may_work_the_teams_mail_gets_the_subject_of_each_run(store, ctx):
    assert await mail_subjects(ctx, [(THREAD, TITLE, "support")]) == {THREAD: "Checkout is down for everyone"}


@pytest.mark.parametrize("ctx", [READER, NOBODY], ids=["a reader of the shared conversation", "no role at all"])
async def test_a_reader_or_anyone_else_gets_none(store, ctx):
    assert await mail_subjects(ctx, [(THREAD, TITLE, "support")]) == {}


async def test_the_rule_is_asked_per_domain(store, monkeypatch):
    """An approver can be named for one domain (`ops=mail-approver`): they read the mail of its runs and not another domain's. The runner's service account is the team's in all."""
    monkeypatch.setattr(settings, "shared_session_approver_roles", "ops=mail-approver")
    runs = [(THREAD, TITLE, "support"), ("sysrun:o", TITLE, "ops")]

    assert await mail_subjects(APPROVER, runs) == {"sysrun:o": "Checkout is down for everyone"}
    assert set(await mail_subjects(RUNNER, runs)) == {THREAD, "sysrun:o"}


async def test_a_person_s_own_chat_is_never_looked_up_even_when_its_title_has_the_shape(store):
    assert await mail_subjects(APPROVER, [("chat-1", TITLE, "support")]) == {}


@pytest.mark.parametrize("title", ["mail-incident-report", "mail-incident-report · ", "mail-incident-report · has a space", "mail-incident-report · x" * 20], ids=["no joiner", "empty", "not a reference", "too long"])
async def test_a_title_that_is_not_playbook_and_reference_is_skipped_without_a_read(title):
    class Unread(InMemoryMailStore):
        async def subjects(self, tenant, message_ids):
            raise AssertionError("nothing valid to look up")

    with mail.mail_store.overriding(Unread()):
        assert await mail_subjects(APPROVER, [(THREAD, title, "support")]) == {}


async def test_another_tenants_message_with_the_same_id_is_never_shown():
    other = InMemoryMailStore()
    other.seed("another-tenant", REF, subject="Not yours")
    with mail.mail_store.overriding(other):
        assert await mail_subjects(APPROVER, [(THREAD, TITLE, "support")]) == {}


async def test_a_run_whose_item_is_not_a_stored_message_has_none_and_a_blank_subject_is_none():
    blank = InMemoryMailStore()
    blank.seed(TENANT, REF, subject="   ")
    with mail.mail_store.overriding(blank):
        assert await mail_subjects(APPROVER, [(THREAD, TITLE, "support")]) == {}
    with mail.mail_store.overriding(InMemoryMailStore()):
        assert await mail_subjects(APPROVER, [(THREAD, TITLE, "support")]) == {}


async def test_the_subject_is_the_senders_text_cleaned_to_one_line_and_cut(store):
    # Written with escapes on purpose: a right-to-left override and a zero-width space are what a sender can use to make a subject read otherwise than it is.
    store.rows[(TENANT, "team@example.com", REF)]["subject"] = "Urgent\n\u202e   outage\u200b  now " + "x" * 300

    shown = (await mail_subjects(APPROVER, [(THREAD, TITLE, "support")]))[THREAD]

    assert shown.startswith("Urgent outage now x") and "\n" not in shown
    assert not {"\u202e", "\u200b"} & set(shown)
    assert len(shown) <= SUBJECT_LIMIT and shown.endswith("…")


async def test_a_store_that_cannot_be_read_leaves_the_list_as_it_was(store):
    store.fail = RuntimeError("db down")

    assert await mail_subjects(APPROVER, [(THREAD, TITLE, "support")]) == {}


async def test_one_read_serves_the_whole_list(store):
    reads: list[list[str]] = []
    real = store.subjects

    async def counted(tenant, message_ids):
        reads.append(list(message_ids))
        return await real(tenant, message_ids)

    store.subjects = counted  # type: ignore[method-assign]  # a test spying on the fake
    await mail_subjects(APPROVER, [("sysrun:1", TITLE, "support"), ("sysrun:2", TITLE, "support"), ("sysrun:3", "mail-incident-report · other", "support")])

    assert reads == [[REF, "other"]]


# -- the two lists ---------------------------------------------------------------------------------------------------------------------------------------------------


async def test_the_session_list_carries_the_subject_of_a_run_and_of_nothing_else(store, conversations):
    async with client_for(APPROVER) as http:
        rows = {row["thread_id"]: row for row in (await http.get("/chat/sessions")).json()}

    assert rows[THREAD]["mail_subject"] == "Checkout is down for everyone"
    assert rows["chat-1"]["mail_subject"] is None, "a person's own chat is titled by what they typed"
    assert rows[THREAD]["title"] == TITLE, "the title is as it was: a client that does not know the field still shows the reference"


async def test_the_session_list_of_a_reader_has_no_subject(store, conversations):
    async with client_for(READER) as http:
        rows = {row["thread_id"]: row for row in (await http.get("/chat/sessions")).json()}

    assert rows[THREAD]["mail_subject"] is None


async def test_needs_you_carries_the_subject_of_a_run_that_waits(store, conversations):
    async with client_for(APPROVER) as http:
        waiting = (await http.get("/chat/approvals")).json()

    assert [(row["thread_id"], row["mail_subject"]) for row in waiting] == [(THREAD, "Checkout is down for everyone")]


async def test_needs_you_of_someone_who_may_not_read_the_mail_has_none_and_still_lists_the_run(store, conversations):
    async with client_for(NOBODY) as http:
        waiting = (await http.get("/chat/approvals")).json()

    assert [(row["thread_id"], row["mail_subject"], row["session_title"]) for row in waiting] == [(THREAD, None, TITLE)]
