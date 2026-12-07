"""The mailbox store's statements against a REAL Postgres (postgres-init/32-mail-items.sql; specs/033): what `tests/adapters/outbound/postgres/test_mailbox_sql.py`'s fake cursor can only echo.

That file pins the statement text; this runs it: the unique key that makes a message stored once however often it is listed, the transaction that writes a page's rows and its cursor together,
the compare-and-set that lets only one pass decide or start a message, the tenant as a real boundary, the sender checks' counts, the retention delete, and the script being safe to apply twice.
Self-skips (never fails) without Docker, like every `integration` test."""
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import errors as pg_errors

from app.adapters.outbound.postgres import mailbox as pg_mailbox
from app.ports.outbound.mail import Attachment, MailMessage
from tests.containers import ensure_postgres
from tests.integration.schema_reapply import reapply

pytestmark = pytest.mark.integration

MAILBOX = "team@corp.com"
NOW = datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def appdata_url() -> str:
    return ensure_postgres()["appdata_database_url"]  # a sync fixture: the helper runs its own loop, which an async one could not


@pytest.fixture
async def store(monkeypatch, appdata_url):
    await reapply(appdata_url, "32-mail-items.sql")  # the cached container may predate it; twice is safe (and is itself a test below)

    @asynccontextmanager
    async def get_connection():
        # NOT autocommit: like `sql_store.get_connection`, the block is one transaction (commit on exit, rollback on an exception).
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    monkeypatch.setattr(pg_mailbox, "get_connection", get_connection)
    return pg_mailbox.PgMailStore()


def tenant() -> str:
    return f"mail-{uuid.uuid4().hex}"


def message(message_id: str, *, sender="ann@customer.com", minutes_ago=10, subject="Order", attachments=()) -> MailMessage:
    return MailMessage(
        message_id=message_id, thread_id="t", received_at=NOW - timedelta(minutes=minutes_ago), sender=sender, reply_to=None, subject=subject, text="body", links=(),
        attachments=tuple(attachments), auth={},
    )


async def fetched(store, t: str, *messages: MailMessage, mailbox: str = MAILBOX) -> None:
    await store.add_ids(t, mailbox, [m.message_id for m in messages], "cur")
    for m in messages:
        await store.save_message(t, mailbox, m, body=m.text, body_truncated=False, flags=("reply_to_differs",))


async def test_an_id_listed_twice_is_one_row_and_the_second_listing_adds_none(store):
    t = tenant()
    assert await store.add_ids(t, MAILBOX, ["a", "b"], "10") == 2
    assert await store.add_ids(t, MAILBOX, ["b", "c"], "11") == 1, "b was already there: the unique key took it for what it was"
    assert await store.cursor(t, MAILBOX) == "11"
    assert await store.to_fetch(t, MAILBOX, 10) == ["a", "b", "c"], "in the order the source listed them"


async def test_the_rows_and_the_cursor_of_a_page_commit_together_or_not_at_all(store):
    t = tenant()
    await store.add_ids(t, MAILBOX, ["kept"], "1")
    with pytest.raises(pg_errors.NotNullViolation):
        await store.add_ids(t, MAILBOX, ["lost"], None)  # type: ignore[arg-type] - the cursor column is NOT NULL: the failure lands AFTER the rows were written
    assert await store.cursor(t, MAILBOX) == "1"
    assert await store.to_fetch(t, MAILBOX, 10) == ["kept"], "the page's row did not survive its cursor failing"


async def test_one_message_id_is_two_rows_for_two_tenants_and_each_reads_only_its_own(store):
    a, b = tenant(), tenant()
    await fetched(store, a, message("same", subject="A's"))
    await fetched(store, b, message("same", subject="B's"))
    assert (await store.item(a, "same")).subject == "A's"
    assert (await store.item(b, "same")).subject == "B's"
    assert await store.item(tenant(), "same") is None


async def test_a_stored_message_keeps_what_the_checks_and_the_agent_need_and_cuts_the_subject(store):
    t = tenant()
    long_subject = "s" * 500
    await store.add_ids(t, MAILBOX, ["m1"], "1")
    await store.save_message(
        t, MAILBOX, message("m1", subject=long_subject, attachments=[Attachment("a.pdf", "application/pdf", 12)]), body="the text", body_truncated=True, flags=("auth_failed", "volume_spike")
    )
    item = await store.item(t, "m1")
    assert (item.sender, item.sender_domain, item.body, item.body_truncated, item.flags, item.fetched) == ("ann@customer.com", "customer.com", "the text", True, ("auth_failed", "volume_spike"), True)
    assert item.attachments == (Attachment("a.pdf", "application/pdf", 12),) and len(item.subject) == 300


async def test_only_one_pass_can_decide_a_message_and_a_decided_message_is_no_longer_to_decide(store):
    t = tenant()
    await fetched(store, t, message("m1"))
    assert [i.message_id for i in await store.to_decide(t, MAILBOX, 10)] == ["m1"]
    kwargs = {"to": "ready", "risk": "clean", "flags": ("x",), "category": "complaint", "labels": ("urgent",), "route": ("support", "mail-customer-complaint"), "reason": None}
    assert await store.decide(t, MAILBOX, "m1", **kwargs) is True
    assert await store.decide(t, MAILBOX, "m1", **kwargs | {"to": "alerted", "route": None}) is False, "the second pass found it already moved"
    assert await store.to_decide(t, MAILBOX, 10) == []
    item = await store.item(t, "m1")
    assert (item.status, item.risk, item.category, item.labels, item.flags) == ("ready", "clean", "complaint", ("urgent",), ("x",))


async def test_only_one_pass_can_settle_a_ready_message_and_its_route_is_read_back_only_while_ready(store):
    t = tenant()
    await fetched(store, t, message("m1"))
    await store.decide(t, MAILBOX, "m1", to="ready", risk="clean", flags=(), category="lead", labels=(), route=("sales", "mail-inbound-lead"), reason=None)
    assert await store.route_of(t, MAILBOX, "m1") == ("sales", "mail-inbound-lead")
    assert [i.message_id for i in await store.to_start(t, MAILBOX, 10)] == ["m1"]
    assert await store.settle(t, MAILBOX, "m1", to="routed") is True
    assert await store.settle(t, MAILBOX, "m1", to="routed") is False
    assert await store.route_of(t, MAILBOX, "m1") is None and await store.to_start(t, MAILBOX, 10) == []


async def test_a_message_that_is_not_ready_cannot_be_settled_and_a_wrong_status_is_refused_by_the_code_and_by_the_table(store, appdata_url):
    t = tenant()
    await fetched(store, t, message("m1"))
    assert await store.settle(t, MAILBOX, "m1", to="routed") is False, "still `new`"
    with pytest.raises(ValueError):
        await store.decide(t, MAILBOX, "m1", to="routed", risk="clean", flags=(), category=None, labels=(), route=None, reason=None)
    async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
        with pytest.raises(pg_errors.CheckViolation):
            await conn.execute("INSERT INTO mail_items (tenant, mailbox, message_id, status) VALUES (%s, %s, 'x', 'approved')", (t, MAILBOX))


async def test_a_failed_attempt_is_counted_only_while_the_message_is_new(store):
    t = tenant()
    await fetched(store, t, message("m1"))
    assert [await store.failed_attempt(t, MAILBOX, "m1"), await store.failed_attempt(t, MAILBOX, "m1")] == [1, 2]
    await store.decide(t, MAILBOX, "m1", to="unplaced", risk="clean", flags=(), category=None, labels=(), route=None, reason="classifier_failed")
    assert await store.failed_attempt(t, MAILBOX, "m1") == 0


async def test_messages_are_decided_oldest_received_first_whatever_order_they_were_fetched_in(store):
    t = tenant()
    await fetched(store, t, message("new", minutes_ago=1), message("old", minutes_ago=90), message("mid", minutes_ago=30))
    assert [i.message_id for i in await store.to_decide(t, MAILBOX, 10)] == ["old", "mid", "new"]
    assert [i.message_id for i in await store.to_decide(t, MAILBOX, 2)] == ["old", "mid"], "and the limit is the database's"


async def test_a_message_the_source_no_longer_has_is_skipped_as_gone_and_never_fetched_again(store):
    t = tenant()
    await store.add_ids(t, MAILBOX, ["m1"], "1")
    await store.gone(t, MAILBOX, "m1")
    assert await store.to_fetch(t, MAILBOX, 10) == []
    item = await store.item(t, "m1")
    assert item.status == "skipped" and item.fetched is False


async def test_the_sender_checks_count_earlier_mail_by_when_it_was_received_this_one_excluded_and_for_this_tenant_only(store):
    t, other = tenant(), tenant()
    await fetched(
        store, t,
        message("old", sender="ann@x.io", minutes_ago=300),
        message("prev", sender="bob@x.io", minutes_ago=30),
        message("same-hour", sender="cy@x.io", minutes_ago=20),
        message("me", sender="ann@x.io", minutes_ago=10),
        message("later", sender="ann@x.io", minutes_ago=1),
    )
    await fetched(store, other, message("theirs", sender="ann@x.io", minutes_ago=15))
    me = await store.item(t, "me")
    history = await store.sender_history(t, me)
    assert history.from_sender_before == 1, "only `old`: not `later` (received after), not me, not the other tenant's"
    assert history.from_domain_recent == 2, "`prev` and `same-hour` in the hour before; `old` is too old, `later` too new, the other tenant's does not count"
    first = await store.sender_history(t, await store.item(t, "old"))
    assert first.from_sender_before == 0


async def test_count_similar_is_one_tenants_category_inside_the_window_without_the_asked_about_message(store):
    t, other = tenant(), tenant()
    await fetched(store, t, *[message(f"o{i}", minutes_ago=10 + i) for i in range(3)], message("old", minutes_ago=60 * 30), message("lead", minutes_ago=5))
    await fetched(store, other, message("theirs", minutes_ago=5))
    for ident in ("o0", "o1", "o2", "old", "theirs"):
        await store.decide(t if ident != "theirs" else other, MAILBOX, ident, to="skipped", risk="clean", flags=(), category="outage", labels=(), route=None, reason=None)
    await store.decide(t, MAILBOX, "lead", to="skipped", risk="clean", flags=(), category="lead", labels=(), route=None, reason=None)
    assert await store.count_similar(t, "outage", since=NOW - timedelta(hours=24), exclude="o0") == 2
    assert await store.count_similar(t, "lead", since=NOW - timedelta(hours=24), exclude="o0") == 1


async def test_retention_deletes_only_what_is_older_in_this_mailbox_of_this_tenant_and_no_more_than_the_limit(store):
    t, other = tenant(), tenant()
    await fetched(store, t, message("a", minutes_ago=60 * 24 * 40), message("b", minutes_ago=60 * 24 * 35), message("c", minutes_ago=60 * 24 * 33), message("fresh", minutes_ago=5))
    await fetched(store, t, message("elsewhere", minutes_ago=60 * 24 * 40), mailbox="other@corp.com")
    await fetched(store, other, message("theirs", minutes_ago=60 * 24 * 40))
    cutoff = NOW - timedelta(days=30)
    assert await store.forget_before(t, MAILBOX, cutoff, 2) == 2, "the limit"
    assert await store.forget_before(t, MAILBOX, cutoff, 100) == 1
    assert [await store.item(t, i) is not None for i in ("a", "b", "c", "fresh", "elsewhere")] == [False, False, False, True, True]
    assert await store.item(other, "theirs") is not None


async def test_last_received_at_is_the_newest_fetched_message_and_ignores_unfetched_ids(store):
    t = tenant()
    assert await store.last_received_at(t, MAILBOX) is None
    await fetched(store, t, message("a", minutes_ago=50), message("b", minutes_ago=20))
    await store.add_ids(t, MAILBOX, ["unfetched"], "2")
    assert await store.last_received_at(t, MAILBOX) == NOW - timedelta(minutes=20)


async def test_the_script_is_safe_to_apply_again_and_keeps_the_rows(store, appdata_url):
    t = tenant()
    await fetched(store, t, message("m1"))
    await reapply(appdata_url, "32-mail-items.sql")
    assert (await store.item(t, "m1")).fetched is True
