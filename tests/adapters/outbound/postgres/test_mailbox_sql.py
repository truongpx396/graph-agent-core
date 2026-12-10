"""The statements `PgMailStore` runs (specs/033). Fake cursors, so this proves statement SHAPE: that every one names the tenant in its WHERE and passes it as a parameter, that a
status changes only from the one the caller named (compare-and-set), that the page of ids and the cursor are written in ONE connection block (one transaction), and that the
store refuses a status a pass may not set. It does not prove what a real Postgres does with them: `tests/integration/test_mailbox_real_postgres.py` does."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest

from app.adapters.outbound.postgres import mailbox as pg
from app.ports.outbound.mail import Attachment, MailItem, MailMessage

NOW = datetime(2026, 12, 7, 10, tzinfo=UTC)


class _Cursor:
    def __init__(self, rows, rowcount):
        self._rows, self.rowcount = rows, rowcount

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self, rows, rowcount):
        self.calls = []
        self._rows, self._rowcount = rows, rowcount

    async def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), tuple(params)))
        return _Cursor(self._rows, self._rowcount)


@pytest.fixture
def connection(monkeypatch):
    holder = {"blocks": 0}

    def use(rows=(), rowcount=1):
        holder["c"] = _Connection(list(rows), rowcount)
        return holder["c"]

    @asynccontextmanager
    async def get_connection():
        holder["blocks"] += 1
        yield holder["c"]

    monkeypatch.setattr(pg, "get_connection", get_connection)
    use.blocks = lambda: holder["blocks"]
    return use


ROW = ("m1", "team@example.com", "new", NOW, "ann@example.com", "example.com", None, "Hi", "body", False, [{"name": "a.zip", "content_type": "application/zip", "size": 5}], None, [], None, [], NOW, "th-1")


def message() -> MailMessage:
    return MailMessage("m1", "t1", NOW, "ann@example.com", None, "Hi", "text", (), (Attachment("a.zip", "application/zip", 5),), {})


def every_statement_names_the_tenant(conn) -> None:
    for sql, params in conn.calls:
        assert "tenant" in sql and "acme" in params, sql


async def test_a_page_of_ids_and_the_cursor_are_written_in_one_block_and_each_id_is_insert_or_ignore(connection):
    conn = connection(rowcount=1)
    added = await pg.PgMailStore().add_ids("acme", "team@example.com", ["m1", "m2"], "150")
    assert added == 2 and connection.blocks() == 1, "the rows and the cursor commit together or not at all"
    inserts = [c for c in conn.calls if c[0].startswith("INSERT INTO mail_items")]
    assert [p[2] for _, p in inserts] == ["m1", "m2"], "in the source's order"
    assert all("ON CONFLICT (tenant, mailbox, message_id) DO NOTHING" in sql for sql, _ in inserts)
    assert "INSERT INTO mail_cursors" in conn.calls[-1][0] and conn.calls[-1][1] == ("acme", "team@example.com", "150")
    every_statement_names_the_tenant(conn)


async def test_an_id_already_stored_is_not_counted_as_added(connection):
    connection(rowcount=0)
    assert await pg.PgMailStore().add_ids("acme", "m", ["m1"], "1") == 0


async def test_reads_name_the_tenant_and_the_mailbox(connection):
    conn = connection([ROW])
    store = pg.PgMailStore()
    await store.to_decide("acme", "team@example.com", 5)
    await store.to_start("acme", "team@example.com", 5)
    await store.to_fetch("acme", "team@example.com", 5)
    await store.cursor("acme", "team@example.com")
    await store.last_received_at("acme", "team@example.com")
    every_statement_names_the_tenant(conn)
    assert all("mailbox = %s" in sql for sql, _ in conn.calls)


async def test_a_pass_decides_only_a_row_that_is_still_new_and_says_so_when_another_pass_got_there_first(connection):
    conn = connection(rowcount=1)
    decided = await pg.PgMailStore().decide("acme", "m", "m1", to="ready", risk="clean", flags=[], category="complaint", labels=["routine"], route=("support", "mail-customer-complaint"), reason=None)
    sql, params = conn.calls[0]
    assert decided is True and sql.endswith("AND status = 'new'") and params[-3:] == ("acme", "m", "m1")
    assert ("support", "mail-customer-complaint") == params[5:7]
    connection(rowcount=0)
    assert await pg.PgMailStore().decide("acme", "m", "m1", to="alerted", risk="hostile", flags=["x"], category=None, labels=[], route=None, reason="r") is False


async def test_settling_a_started_message_moves_only_a_ready_row(connection):
    conn = connection(rowcount=1)
    assert await pg.PgMailStore().settle("acme", "m", "m1", to="routed") is True
    assert conn.calls[0][0].endswith("AND status = 'ready'")
    connection(rowcount=0)
    assert await pg.PgMailStore().settle("acme", "m", "m1", to="routed") is False


@pytest.mark.parametrize("to", ["new", "routed", "banana"])
async def test_a_pass_cannot_decide_to_a_status_that_is_not_a_decision(connection, to):
    connection()
    with pytest.raises(ValueError):
        await pg.PgMailStore().decide("acme", "m", "m1", to=to, risk="clean", flags=[], category=None, labels=[], route=None, reason=None)


@pytest.mark.parametrize("to", ["new", "ready", "alerted", "banana"])
async def test_a_started_message_settles_only_to_routed_or_unplaced(connection, to):
    connection()
    with pytest.raises(ValueError):
        await pg.PgMailStore().settle("acme", "m", "m1", to=to)


async def test_saving_a_fetched_message_touches_only_a_new_row_and_derives_the_sender_domain_and_cuts_the_subject(connection):
    conn = connection()
    await pg.PgMailStore().save_message("acme", "m", message(), body="text", body_truncated=True, flags=["link_mismatch"])
    sql, params = conn.calls[0]
    assert "status = 'new'" in sql and "left(%s, %s)" in sql
    assert "example.com" in params and 300 in params and True in params
    assert any(isinstance(p, str) and '"name": "a.zip"' in p for p in params), "the attachments go in as JSON: names, never content"
    assert ["link_mismatch"] in params, "the checks that needed the whole message are kept with the row"


async def test_an_item_read_is_by_the_callers_tenant_so_another_tenants_id_reads_as_absent(connection):
    conn = connection([])
    assert await pg.PgMailStore().item("acme", "m1") is None
    sql, params = conn.calls[0]
    assert "WHERE tenant = %s AND message_id = %s" in sql and params == ("acme", "m1")


async def test_the_subjects_of_a_list_are_one_read_by_the_callers_tenant_and_an_empty_list_reads_nothing(connection):
    conn = connection([("m1", "Checkout is down"), ("m2", None)])
    assert await pg.PgMailStore().subjects("acme", ["m1", "m2", "gone"]) == {"m1": "Checkout is down", "m2": ""}
    (sql, params), = conn.calls
    assert "WHERE tenant = %s AND message_id = ANY(%s)" in sql and "DISTINCT ON (message_id)" in sql and params == ("acme", ["m1", "m2", "gone"])
    assert "ORDER BY message_id, received_at DESC NULLS LAST" in sql, "the newest row of an id, as `item` reads it"
    quiet = connection([])
    assert await pg.PgMailStore().subjects("acme", []) == {} and quiet.calls == []


async def test_a_stored_row_becomes_an_item_with_its_attachments_and_whether_it_was_fetched(connection):
    connection([ROW])
    item = await pg.PgMailStore().item("acme", "m1")
    assert isinstance(item, MailItem) and item.attachments == (Attachment("a.zip", "application/zip", 5),) and item.fetched is True and item.thread_id == "th-1"
    unfetched = list(ROW)
    unfetched[15] = None
    connection([tuple(unfetched)])
    assert (await pg.PgMailStore().item("acme", "m1")).fetched is False


async def test_the_sender_history_is_by_time_received_and_names_the_tenant_in_every_count(connection):
    conn = connection([(2, 7, 3, 0)])
    item = MailItem("m1", "team@example.com", "new", NOW, "ann@example.com", "example.com", None, "s", "b", False, (), None, (), None, (), True, thread_id="th-1")
    history = await pg.PgMailStore().sender_history("acme", item)
    sql, params = conn.calls[0]
    assert (history.from_sender_before, history.from_domain_recent, history.thread_before, history.thread_from_domain) == (2, 7, 3, 0)
    assert sql.count("tenant = %s") == 4 and params.count("acme") == 4 and "received_at < %s" in sql and "interval '1 hour'" in sql


async def test_the_thread_counts_read_only_this_mailboxs_thread_and_leave_out_its_own_replies(connection):
    conn = connection([(0, 0, 0, 0)])
    item = MailItem("m1", "team@example.com", "new", NOW, "ann@example.com", "example.com", None, "s", "b", False, (), None, (), None, (), True, thread_id="th-1")
    await pg.PgMailStore().sender_history("acme", item)
    sql, params = conn.calls[0]
    assert sql.count("thread_id = %s") == 2 and sql.count("sender <> %s") == 2 and params.count("th-1") == 2
    assert params.count("team@example.com") == 4  # each thread count names the mailbox twice: whose rows, and whose replies are left out


async def test_the_count_of_similar_names_the_tenant_and_leaves_out_the_message_itself(connection):
    conn = connection([(3,)])
    assert await pg.PgMailStore().count_similar("acme", "outage", since=NOW, exclude="m1") == 3
    sql, params = conn.calls[0]
    assert "tenant = %s" in sql and "message_id <> %s" in sql and params == ("acme", "outage", NOW, "m1")


async def test_retention_deletes_a_bounded_batch_of_the_tenants_old_rows(connection):
    conn = connection(rowcount=4)
    assert await pg.PgMailStore().forget_before("acme", "m", NOW, 100) == 4
    sql, params = conn.calls[0]
    assert sql.startswith("DELETE FROM mail_items") and "tenant = %s" in sql and "LIMIT %s" in sql and params == ("acme", "m", NOW, 100)


SINCE = datetime(2026, 11, 30, 10, tzinfo=UTC)


async def test_the_week_overview_is_five_reads_in_one_block_each_naming_the_tenant_and_the_window(connection):
    conn = connection(rows=[])

    overview = await pg.PgMailStore().week_overview("acme", SINCE, unplaced_limit=7)

    assert connection.blocks() == 1 and len(conn.calls) == 5 and overview.total == 0
    every_statement_names_the_tenant(conn)
    assert all(SINCE in params and "received_at >= %s" in sql and "fetched_at IS NOT NULL" in sql for sql, params in conn.calls)
    assert conn.calls[-1][1] == ("acme", SINCE, 7) and "status = 'unplaced'" in conn.calls[-1][0], "only the newest that fell through, bounded"


async def test_repeat_senders_group_by_address_inside_the_tenant_and_have_a_floor_and_a_bound(connection):
    conn = connection(rows=[("ann@example.com", 4, 1, 0, NOW, NOW, ["lead", "complaint"])])

    found = await pg.PgMailStore().repeat_senders("acme", SINCE, min_messages=3, limit=8)

    (sql, params), = conn.calls
    assert "tenant = %s" in sql and "GROUP BY sender" in sql and "HAVING count(*) FILTER (WHERE received_at >= %s) >= %s" in sql and "LIMIT %s" in sql
    assert params == (SINCE, SINCE, SINCE, "acme", SINCE, 3, 8)
    assert found[0].in_window == 4 and found[0].before_window == 1 and found[0].categories == ("complaint", "lead")


async def test_a_sender_summary_is_for_one_address_of_this_tenant_and_none_when_nothing_is_kept(connection):
    conn = connection(rows=[])

    assert await pg.PgMailStore().sender_summary("acme", "ann@example.com", SINCE) is None

    (sql, params), = conn.calls
    assert "tenant = %s" in sql and "sender = %s" in sql and params == (SINCE, SINCE, SINCE, "acme", "ann@example.com")


async def test_a_saved_message_keeps_its_thread_for_the_reply_check(connection):
    conn = connection()
    await pg.PgMailStore().save_message("acme", "m", message(), body="text", body_truncated=False, flags=[])
    sql, params = conn.calls[0]
    assert "thread_id = %s" in sql and "t1" in params


async def test_the_rows_waiting_for_a_reply_are_this_mailboxs_routed_ones_with_a_thread_and_no_reply_yet_oldest_first_and_bounded(connection):
    conn = connection(rows=[("m1", "th1", NOW)])

    waiting = await pg.PgMailStore().awaiting_reply("acme", "team@example.com", since=SINCE, limit=500)

    sql, params = conn.calls[0]
    assert [w.thread_id for w in waiting] == ["th1"]
    assert "status = 'routed'" in sql and "replied_at IS NULL" in sql and "thread_id IS NOT NULL" in sql and "ORDER BY received_at" in sql
    assert params == ("acme", "team@example.com", SINCE, 500)


async def test_a_reply_is_marked_once_for_this_tenants_rows_and_marking_none_touches_nothing(connection):
    conn = connection(rowcount=2)

    assert await pg.PgMailStore().mark_replied("acme", "team@example.com", ["m1", "m2"], at=NOW) == 2
    sql, params = conn.calls[0]
    assert "replied_at IS NULL" in sql and "message_id = ANY(%s)" in sql and params == (NOW, "acme", "team@example.com", ["m1", "m2"])
    assert await pg.PgMailStore().mark_replied("acme", "team@example.com", [], at=NOW) == 0 and len(conn.calls) == 1


async def test_with_a_cutoff_the_overview_adds_one_read_of_the_unanswered_with_their_full_count(connection):
    conn = connection(rows=[])
    cutoff = NOW

    overview = await pg.PgMailStore().week_overview("acme", SINCE, unplaced_limit=7, unanswered_before=cutoff, unanswered_limit=4)

    assert len(conn.calls) == 6 and overview.unanswered == () and overview.unanswered_total == 0
    every_statement_names_the_tenant(conn)
    sql, params = conn.calls[-1]
    assert "status = 'routed'" in sql and "replied_at IS NULL" in sql and "thread_id IS NOT NULL" in sql and "count(*) OVER ()" in sql
    assert params == ("acme", SINCE, cutoff, 4)
