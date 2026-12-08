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
    await reapply(appdata_url, "33-mail-items-replies.sql")

    @asynccontextmanager
    async def get_connection():
        # NOT autocommit: like `sql_store.get_connection`, the block is one transaction (commit on exit, rollback on an exception).
        async with await psycopg.AsyncConnection.connect(appdata_url) as conn:
            yield conn

    monkeypatch.setattr(pg_mailbox, "get_connection", get_connection)
    return pg_mailbox.PgMailStore()


def tenant() -> str:
    return f"mail-{uuid.uuid4().hex}"


def message(message_id: str, *, sender="ann@customer.com", minutes_ago=10, subject="Order", attachments=(), thread_id="t") -> MailMessage:
    return MailMessage(
        message_id=message_id, thread_id=thread_id, received_at=NOW - timedelta(minutes=minutes_ago), sender=sender, reply_to=None, subject=subject, text="body", links=(),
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


async def test_the_thread_counts_read_this_mailboxs_earlier_messages_in_the_thread_without_its_own_replies_or_another_tenants(store):
    t, other = tenant(), tenant()
    await fetched(
        store, t,
        message("cust", sender="ann@customer.com", minutes_ago=300, thread_id="th"),
        message("ours", sender=MAILBOX, minutes_ago=200, thread_id="th"),
        message("elsewhere", sender="zed@stranger.io", minutes_ago=100, thread_id="another"),
        message("stranger", sender="acct@stranger.io", minutes_ago=10, thread_id="th"),
        message("after", sender="bob@customer.com", minutes_ago=1, thread_id="th"),
    )
    await fetched(store, other, message("theirs", sender="x@stranger.io", minutes_ago=50, thread_id="th"))
    assert (await store.item(t, "stranger")).thread_id == "th"
    hijack = await store.sender_history(t, await store.item(t, "stranger"))
    assert (hijack.thread_before, hijack.thread_from_domain) == (1, 0), "only `cust`: not the mailbox's reply, not another thread, not later, not the other tenant's"
    colleague = await store.sender_history(t, await store.item(t, "after"))
    assert (colleague.thread_before, colleague.thread_from_domain) == (2, 1), "`cust` (same domain) and `stranger`"
    first = await store.sender_history(t, await store.item(t, "cust"))
    assert (first.thread_before, first.thread_from_domain) == (0, 0)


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


# -- the weekly review's reads (specs/033 "Scenario B") ---------------------------------------------------------------------------------------------------------------------------------


async def seed(store, t: str, message_id: str, *, sender="ann@customer.com", minutes_ago=10, category=None, risk=None, status=None, reason=None) -> None:
    """A row as a pass leaves it, written through the store's own methods."""
    await store.add_ids(t, MAILBOX, [message_id], "c")
    await store.save_message(t, MAILBOX, message(message_id, sender=sender, minutes_ago=minutes_ago), body="body", body_truncated=False, flags=[])
    if status is not None:
        await store.decide(t, MAILBOX, message_id, to=status, risk=risk or "clean", flags=[], category=category, labels=[], route=None, reason=reason)


async def test_the_week_overview_counts_only_this_tenants_fetched_mail_inside_the_window(store):
    t, other = tenant(), tenant()
    await seed(store, t, "a", minutes_ago=60, category="outage", status="ready")
    await seed(store, t, "b", minutes_ago=120, category="outage", status="alerted", risk="hostile")
    await seed(store, t, "c", minutes_ago=180, category=None, status="unplaced", reason="no_route")
    await seed(store, t, "old", minutes_ago=60 * 24 * 12, category="outage", status="ready")  # outside the window
    await store.add_ids(t, MAILBOX, ["never-fetched"], "c")  # an id with no body is not mail yet
    await seed(store, other, "x", minutes_ago=30, category="outage", status="ready")

    overview = await store.week_overview(t, NOW - timedelta(days=7), unplaced_limit=5)

    assert overview.total == 3
    assert overview.by_category == {"outage": 2, "unclassified": 1}
    assert overview.by_status == {"alerted": 1, "ready": 1, "unplaced": 1}
    assert overview.by_risk == {"clean": 2, "hostile": 1}
    assert sum(n for _, n in overview.by_day) == 3
    assert [(u.message_id, u.reason) for u in overview.unplaced] == [("c", "no_route")]


async def test_the_overview_bounds_how_many_that_fell_through_it_lists_newest_first_but_counts_them_all(store):
    t = tenant()
    for n in range(4):
        await seed(store, t, f"u{n}", minutes_ago=100 - n, category="complaint", status="unplaced", reason="no_route")

    overview = await store.week_overview(t, NOW - timedelta(days=7), unplaced_limit=2)

    assert [u.message_id for u in overview.unplaced] == ["u3", "u2"] and overview.by_status["unplaced"] == 4


async def test_repeat_senders_need_the_floor_in_the_window_and_count_what_came_before(store):
    t, other = tenant(), tenant()
    for n in range(3):
        await seed(store, t, f"a{n}", sender="ann@customer.com", minutes_ago=60 * (n + 1), category="lead", status="ready")
    await seed(store, t, "a-old", sender="ann@customer.com", minutes_ago=60 * 24 * 20, category="complaint", status="ready", risk="suspicious")
    await seed(store, t, "b0", sender="bob@customer.com", minutes_ago=30, category="lead", status="ready")  # once is not a pattern
    for n in range(3):
        await seed(store, other, f"z{n}", sender="ann@customer.com", minutes_ago=60, category="lead", status="ready")

    found = await store.repeat_senders(t, NOW - timedelta(days=7), min_messages=3, limit=5)

    assert [(s.sender, s.in_window, s.before_window, s.categories, s.risky) for s in found] == [("ann@customer.com", 3, 1, ("lead",), 1)]


async def test_a_sender_summary_spans_everything_kept_and_is_empty_for_another_tenants_address(store):
    t, other = tenant(), tenant()
    await seed(store, t, "a", sender="ann@customer.com", minutes_ago=60, category="lead", status="ready")
    await seed(store, t, "b", sender="ann@customer.com", minutes_ago=60 * 24 * 30, category="complaint", status="ready")

    mine = await store.sender_summary(t, "ann@customer.com", NOW - timedelta(days=7))

    assert mine is not None and (mine.in_window, mine.before_window) == (1, 1) and mine.first_received < mine.last_received
    assert await store.sender_summary(other, "ann@customer.com", NOW - timedelta(days=7)) is None


async def routed(store, t: str, *messages: MailMessage) -> None:
    await fetched(store, t, *messages)
    for m in messages:
        await store.decide(t, MAILBOX, m.message_id, to="ready", risk="clean", flags=[], category="complaint", labels=[], route=("support", "mail-customer-complaint"), reason=None)
        await store.settle(t, MAILBOX, m.message_id, to="routed")


async def test_replies_are_tracked_by_thread_marked_once_and_the_overview_lists_only_what_waited_past_the_cutoff(store):
    """Pattern 154 on a real server: the thread is kept at fetch, a reply is marked once (a second pass keeps the first time), and the overview's window count is the full count
    while its list is bounded."""
    t, other = tenant(), tenant()
    await routed(store, t, *(message(f"m{n}", minutes_ago=60 * (50 + n), thread_id=f"th{n}") for n in range(4)), message("young", minutes_ago=60, thread_id="th-y"))
    await routed(store, other, message("theirs", minutes_ago=60 * 60, thread_id="th0"))

    waiting = await store.awaiting_reply(t, MAILBOX, since=NOW - timedelta(days=8), limit=10)
    assert [w.message_id for w in waiting] == ["m3", "m2", "m1", "m0", "young"] and waiting[0].thread_id == "th3", "oldest first, this tenant's only"

    assert await store.mark_replied(t, MAILBOX, ["m0", "theirs"], at=NOW - timedelta(hours=1)) == 1, "another tenant's id is not this tenant's row"
    assert await store.mark_replied(t, MAILBOX, ["m0"], at=NOW) == 0, "marked once"

    overview = await store.week_overview(t, NOW - timedelta(days=7), unplaced_limit=5, unanswered_before=NOW - timedelta(hours=48), unanswered_limit=2)
    assert overview.unanswered_total == 3 and [u.message_id for u in overview.unanswered] == ["m3", "m2"], "m0 was answered, `young` is under 48 hours, the list is bounded"
    assert (await store.week_overview(t, NOW - timedelta(days=7), unplaced_limit=5)).unanswered_total == 0, "no cutoff, no read"

