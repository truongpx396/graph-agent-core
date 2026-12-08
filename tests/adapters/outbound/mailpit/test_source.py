"""The Mailpit `MailSource` (`app/adapters/outbound/mailpit/source.py`) against a fake Mailpit that answers as v1.27 was measured to (2026-12-08): newest first,
`MessageID` without angle brackets, `Created` in milliseconds, the raw source and the headers as JSON, a second copy of one `Message-ID` kept as a second message."""
import email
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import bootstrap
from app.adapters.outbound.gmail.mime import parse_message
from app.adapters.outbound.gmail.source import GmailMailSource
from app.adapters.outbound.mailpit.source import (
    MailpitMailSource,
    parse_rfc822,
    ref_of,
    thread_of,
)
from app.core.config import settings
from app.ports.outbound.mail import (
    MailNotConfiguredError,
    MailSource,
    MailSourceError,
    mail_source,
)
from scripts.mail_scenarios import catalog as cat
from scripts.mail_scenarios.render import gmail_json, reply_rfc822, rfc822
from tests.fakes.conformance import mismatches

MAILBOX = "team@orbitly.example"
T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def raw(message_id: str | None, *, sender: str = "jo@brightway-shop.example", references: str = "", date: str = "Mon, 07 Dec 2026 09:00:00 +0000") -> bytes:
    lines = [f"From: Jo <{sender}>", f"To: {MAILBOX}", "Subject: Order 5521", f"Date: {date}"]
    lines += [f"Message-ID: <{message_id}>"] if message_id else []
    lines += [f"References: {references}"] if references else []
    return ("\r\n".join([*lines, "Content-Type: text/plain; charset=utf-8", "", "Where is my order?"]) + "\r\n").encode()


class Mailpit:
    """Messages as Mailpit keeps them, answered through its REST API. Records the requests."""

    def __init__(self) -> None:
        self.messages: list[dict] = []  # oldest first
        self.requests: list[httpx.Request] = []
        self.status = 200

    def add(self, source: bytes, *, created: datetime) -> str:
        parsed = email.message_from_bytes(source)
        mailpit_id = f"Mp{len(self.messages):020d}"
        self.messages.append(
            {
                "ID": mailpit_id, "MessageID": (parsed["Message-ID"] or "").strip("<>"), "From": {"Name": "", "Address": email.utils.parseaddr(parsed["From"] or "")[1]},
                "Created": created.isoformat().replace("+00:00", "Z"), "raw": source, "headers": {k: parsed.get_all(k) for k in parsed.keys()},  # noqa: SIM118 - a Message's own keys()
            }
        )
        return mailpit_id

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status)
        path = request.url.path
        if path in ("/api/v1/messages", "/api/v1/search"):
            found = list(reversed(self.messages))
            if query := request.url.params.get("query"):
                wanted = query.removeprefix('from:"').removesuffix('"')
                found = [m for m in found if m["From"]["Address"] == wanted]
            start, limit = int(request.url.params.get("start", 0)), int(request.url.params.get("limit", 50))
            page = [{k: v for k, v in m.items() if k not in ("raw", "headers")} for m in found[start:start + limit]]
            return httpx.Response(200, json={"total": len(found), "messages": page})
        for m in self.messages:
            if path == f"/api/v1/message/{m['ID']}/raw":
                return httpx.Response(200, content=m["raw"])
            if path == f"/api/v1/message/{m['ID']}/headers":
                return httpx.Response(200, json=m["headers"])
        return httpx.Response(404)


@pytest.fixture
def server(monkeypatch) -> Mailpit:
    monkeypatch.setattr(settings, "mailpit_url", "http://mailpit.test:8025")
    monkeypatch.setattr(settings, "mail_watch_mailbox", MAILBOX)
    return Mailpit()


def source(server: Mailpit) -> MailpitMailSource:
    return MailpitMailSource(transport=httpx.MockTransport(server))


def test_it_is_the_mail_source_port():
    assert not mismatches(MailSource, MailpitMailSource())


async def test_a_message_is_listed_by_its_message_id_and_a_second_copy_of_it_is_the_same_message(server):
    """A redelivery (the demo's REPEAT=1) is one message to the watcher, as Gmail's is: the id is the Message-ID's, not Mailpit's per-copy id."""
    server.add(raw("a1@catalog.example"), created=T0)
    server.add(raw("a1@catalog.example"), created=T0 + timedelta(minutes=1))
    server.add(raw("b2@catalog.example"), created=T0 + timedelta(minutes=2))

    found = await source(server).list_new(None, since=T0 - timedelta(hours=1))

    assert found.ids == (ref_of("a1@catalog.example", ""), ref_of("b2@catalog.example", "")), "oldest first, the copy once"
    assert all(len(i) <= 64 and i.isalnum() for i in found.ids), "a valid system-run reference whatever the sender wrote"


async def test_the_mailboxs_own_mail_is_not_in_the_inbox_and_a_message_with_no_message_id_keeps_mailpits_id(server):
    server.add(raw("reply@catalog.example", sender=MAILBOX), created=T0)
    mailpit_id = server.add(raw(None), created=T0 + timedelta(minutes=1))

    found = await source(server).list_new(None, since=T0 - timedelta(hours=1))

    assert found.ids == (mailpit_id,)


async def test_the_cursor_is_the_newest_arrival_and_the_next_listing_starts_at_it_not_before(server):
    server.add(raw("old@catalog.example"), created=T0 - timedelta(hours=2))
    server.add(raw("a1@catalog.example"), created=T0)
    first = await source(server).list_new(None, since=T0 - timedelta(hours=1))
    server.add(raw("b2@catalog.example"), created=T0 + timedelta(minutes=5))

    second = await source(server).list_new(first.cursor, since=T0 - timedelta(days=9))

    assert first.ids == (ref_of("a1@catalog.example", ""),), "older than `since` is not listed"
    assert second.ids == (ref_of("a1@catalog.example", ""), ref_of("b2@catalog.example", "")), "the boundary again (the store absorbs it), then what is new"
    assert datetime.fromisoformat(first.cursor) == T0


async def test_a_cursor_that_is_not_a_time_is_a_resync_of_the_window(server):
    server.add(raw("a1@catalog.example"), created=T0)

    found = await source(server).list_new("history-123", since=T0 - timedelta(hours=1))

    assert found.resynced and found.ids == (ref_of("a1@catalog.example", ""),)


async def test_get_reads_the_first_copy_even_from_a_process_that_never_listed_it(server):
    server.add(raw("a1@catalog.example", date="Thu, 03 Dec 2026 10:00:00 +0000"), created=T0)

    message = await source(server).get(ref_of("a1@catalog.example", ""))

    assert message is not None and message.sender == "jo@brightway-shop.example" and message.text == "Where is my order?"
    assert message.received_at == datetime(2026, 12, 3, 10, 0, tzinfo=UTC), "the Date header: how the demo backdates a message"
    assert await source(server).get(ref_of("gone@catalog.example", "")) is None


async def test_the_team_reply_in_a_thread_is_found_as_sent_in_that_thread(server):
    server.add(raw("a1@catalog.example", references="<root@catalog.example>"), created=T0)
    server.add(raw("reply@catalog.example", sender=MAILBOX, references="<root@catalog.example> <a1@catalog.example>"), created=T0 + timedelta(minutes=3))
    server.add(raw("x@catalog.example", sender="someone@else.example", references="<other@catalog.example>"), created=T0 + timedelta(minutes=4))

    sent = await source(server).sent_thread_ids(since=T0 - timedelta(hours=1))
    message = await source(server).get(ref_of("a1@catalog.example", ""))

    assert message is not None and sent == frozenset({message.thread_id})


def test_the_thread_is_the_first_reference_else_the_one_replied_to_else_its_own_id():
    assert thread_of({"references": ["<r1@x> <r2@x>"], "in-reply-to": ["<r2@x>"], "message-id": ["<m@x>"]}) == thread_of({"message-id": ["<r1@x>"]})
    assert thread_of({"in-reply-to": ["<r2@x>"], "message-id": ["<m@x>"]}) == thread_of({"message-id": ["<r2@x>"]})
    assert thread_of({}) == ""


async def test_an_error_from_mailpit_is_a_source_error_and_no_address_is_not_configured(server, monkeypatch):
    server.status = 503
    with pytest.raises(MailSourceError):
        await source(server).list_new(None, since=T0)

    monkeypatch.setattr(settings, "mailpit_url", "")
    with pytest.raises(MailNotConfiguredError):
        await source(server).list_new(None, since=T0)


def test_a_header_the_parser_cannot_read_is_kept_as_written_not_a_failure():
    message = parse_rfc822(b"From: \"Broken <\r\nSubject: =?bogus?Q?x?=\r\nDate: not a date\r\n\r\nbody\r\n", ref="r", received_fallback=T0)

    assert message.text == "body" and message.received_at == T0


@pytest.mark.parametrize("ref", sorted(cat.load().messages))
def test_every_catalog_email_reads_the_same_sent_over_smtp_as_handed_over_by_gmail(ref):
    """The demo sends the catalog as RFC 822 to Mailpit; the CI replay hands it over as Gmail's JSON. Both must give the checks the same message, or the demo
    would show something the replay never tested."""
    message = cat.load().messages[ref]
    gmail = parse_message(gmail_json(message, mailbox=MAILBOX, received_at=T0))
    smtp = parse_rfc822(rfc822(message, mailbox=MAILBOX, received_at=T0), ref=gmail.message_id, received_fallback=T0)

    for field in ("received_at", "sender", "reply_to", "subject", "text", "links", "auth", "sender_name", "hidden_text", "automatic"):
        assert getattr(smtp, field) == getattr(gmail, field), field
    assert [(a.name, a.content_type) for a in smtp.attachments] == [(a.name, a.content_type) for a in gmail.attachments]


def test_the_teams_reply_is_from_the_mailbox_in_the_messages_thread():
    message = cat.load().messages["core/complaint/order-never-arrived"]
    reply = parse_rfc822(reply_rfc822(message, mailbox=MAILBOX, sent_at=T0), ref="r", received_fallback=T0)
    original = parse_rfc822(rfc822(message, mailbox=MAILBOX, received_at=T0), ref="o", received_fallback=T0)

    assert reply.sender == MAILBOX and reply.thread_id == original.thread_id


def test_bootstrap_reads_mailpit_only_on_a_development_stack(monkeypatch):
    """A mail sink lets anyone who can reach it set a message's date, thread and sender: a deployment pointed at it by a setting refuses to start."""
    monkeypatch.setattr(settings, "mail_source", "mailpit")
    monkeypatch.setattr(settings, "environment", "production")
    with pytest.raises(RuntimeError, match="ENVIRONMENT=dev"):
        bootstrap.adapters()

    monkeypatch.setattr(settings, "environment", "dev")
    assert isinstance(bootstrap.adapters()[mail_source], MailpitMailSource)
    monkeypatch.setattr(settings, "mail_source", "gmail")
    assert isinstance(bootstrap.adapters()[mail_source], GmailMailSource)
