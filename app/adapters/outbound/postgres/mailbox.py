"""The `MailStore` adapter (`app/ports/outbound/mail.py`) over the appdata Postgres: `mail_items` and `mail_cursors` (postgres-init/32-mail-items.sql).

Statements only. Every one filters on the tenant. A status changes by compare-and-set (`WHERE status = <the one the caller read>`), so a second pass that reaches the same
row finds it moved and changes nothing. A single `get_connection()` block is one transaction (`app/platform/sql_store.py`): `add_ids` writes the rows and the cursor in one.
"""
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.platform.sql_store import get_connection
from app.ports.outbound.mail import (
    Attachment,
    AwaitingReply,
    Category,
    MailItem,
    MailMessage,
    Risk,
    SenderHistory,
    SenderSummary,
    Status,
    UnansweredItem,
    UnplacedItem,
    WeekOverview,
)

_SUBJECT_MAX = 300  # the watcher cuts it too; the column does not trust the caller
_DECIDED_TO = ("ready", "alerted", "unplaced", "skipped")
_SETTLED_TO = ("routed", "unplaced")

_ITEM_COLUMNS = (
    "message_id, mailbox, status, received_at, sender, sender_domain, reply_to, subject, body, body_truncated, attachments, risk, flags, category, labels, fetched_at, "
    "thread_id"
)


def _domain_of(address: str) -> str:
    return address.rsplit("@", 1)[1] if "@" in address else ""


def _item(row: tuple[Any, ...]) -> MailItem:
    attachments = row[10] if isinstance(row[10], list) else json.loads(row[10] or "[]")
    return MailItem(
        message_id=row[0],
        mailbox=row[1],
        status=row[2],
        received_at=row[3],
        sender=row[4],
        sender_domain=row[5],
        reply_to=row[6],
        subject=row[7],
        body=row[8],
        body_truncated=row[9],
        attachments=tuple(Attachment(name=a["name"], content_type=a["content_type"], size=int(a["size"])) for a in attachments),
        risk=row[11],
        flags=tuple(row[12] or ()),
        category=row[13],
        labels=tuple(row[14] or ()),
        fetched=row[15] is not None,
        thread_id=row[16],
    )


class PgMailStore:
    async def cursor(self, tenant: str, mailbox: str) -> str | None:
        async with get_connection() as conn:
            cur = await conn.execute("SELECT history_cursor FROM mail_cursors WHERE tenant = %s AND mailbox = %s", (tenant, mailbox))
            row = await cur.fetchone()
            return None if row is None else row[0]

    async def last_received_at(self, tenant: str, mailbox: str) -> datetime | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT max(received_at) FROM mail_items WHERE tenant = %s AND mailbox = %s AND fetched_at IS NOT NULL", (tenant, mailbox)
            )
            row = await cur.fetchone()
            return None if row is None else row[0]

    async def add_ids(self, tenant: str, mailbox: str, ids: Sequence[str], cursor: str) -> int:
        # One block: the rows and the cursor commit together, so a crash leaves either both or neither, and a rerun re-lists what the old cursor still names.
        added = 0
        async with get_connection() as conn:
            for message_id in ids:  # in the source's order: `seq` is what "oldest first" reads
                cur = await conn.execute(
                    "INSERT INTO mail_items (tenant, mailbox, message_id) VALUES (%s, %s, %s) ON CONFLICT (tenant, mailbox, message_id) DO NOTHING",
                    (tenant, mailbox, message_id),
                )
                added += max(cur.rowcount, 0)
            await conn.execute(
                "INSERT INTO mail_cursors (tenant, mailbox, history_cursor) VALUES (%s, %s, %s) "
                "ON CONFLICT (tenant, mailbox) DO UPDATE SET history_cursor = EXCLUDED.history_cursor, updated_at = now()",
                (tenant, mailbox, cursor),
            )
        return added

    async def to_fetch(self, tenant: str, mailbox: str, limit: int) -> list[str]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT message_id FROM mail_items WHERE tenant = %s AND mailbox = %s AND status = 'new' AND fetched_at IS NULL ORDER BY seq LIMIT %s",
                (tenant, mailbox, limit),
            )
            return [row[0] for row in await cur.fetchall()]

    async def save_message(self, tenant: str, mailbox: str, message: MailMessage, *, body: str, body_truncated: bool, flags: Sequence[str]) -> None:
        attachments = [{"name": a.name, "content_type": a.content_type, "size": a.size} for a in message.attachments]
        async with get_connection() as conn:
            await conn.execute(
                "UPDATE mail_items SET fetched_at = now(), received_at = %s, sender = %s, sender_domain = %s, reply_to = %s, subject = left(%s, %s), "
                "body = %s, body_truncated = %s, attachments = %s::jsonb, flags = %s, thread_id = %s "
                "WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'new'",
                (
                    message.received_at, message.sender, _domain_of(message.sender), message.reply_to, message.subject, _SUBJECT_MAX,
                    body, body_truncated, json.dumps(attachments), list(flags), message.thread_id or None, tenant, mailbox, message.message_id,
                ),
            )

    async def gone(self, tenant: str, mailbox: str, message_id: str) -> None:
        async with get_connection() as conn:
            await conn.execute(
                "UPDATE mail_items SET status = 'skipped', reason = 'gone', decided_at = now() "
                "WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'new'",
                (tenant, mailbox, message_id),
            )

    async def to_decide(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        async with get_connection() as conn:
            cur = await conn.execute(
                f"SELECT {_ITEM_COLUMNS} FROM mail_items WHERE tenant = %s AND mailbox = %s AND status = 'new' AND fetched_at IS NOT NULL "
                "ORDER BY received_at, seq LIMIT %s",
                (tenant, mailbox, limit),
            )
            return [_item(row) for row in await cur.fetchall()]

    async def to_start(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        async with get_connection() as conn:
            cur = await conn.execute(
                f"SELECT {_ITEM_COLUMNS} FROM mail_items WHERE tenant = %s AND mailbox = %s AND status = 'ready' ORDER BY received_at, seq LIMIT %s",
                (tenant, mailbox, limit),
            )
            return [_item(row) for row in await cur.fetchall()]

    async def sender_history(self, tenant: str, item: MailItem) -> SenderHistory:
        # "Before" is by the time it was RECEIVED: a burst fetched together still has a first message from a new sender. The thread counts leave out the mailbox's own
        # mail (its replies are not a party to the thread), and a message with no thread counts nothing (`thread_id = NULL` matches no row).
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT "
                "(SELECT count(*) FROM mail_items WHERE tenant = %s AND sender = %s AND sender <> '' AND message_id <> %s AND fetched_at IS NOT NULL AND received_at < %s), "
                "(SELECT count(*) FROM mail_items WHERE tenant = %s AND sender_domain = %s AND sender_domain <> '' AND message_id <> %s AND fetched_at IS NOT NULL "
                "AND received_at <= %s AND received_at > %s - interval '1 hour'), "
                "(SELECT count(*) FROM mail_items WHERE tenant = %s AND mailbox = %s AND thread_id = %s AND message_id <> %s AND fetched_at IS NOT NULL "
                "AND received_at < %s AND sender <> '' AND sender <> %s), "
                "(SELECT count(*) FROM mail_items WHERE tenant = %s AND mailbox = %s AND thread_id = %s AND message_id <> %s AND fetched_at IS NOT NULL "
                "AND received_at < %s AND sender <> %s AND sender_domain = %s AND sender_domain <> '')",
                (
                    tenant, item.sender, item.message_id, item.received_at,
                    tenant, item.sender_domain, item.message_id, item.received_at, item.received_at,
                    tenant, item.mailbox, item.thread_id, item.message_id, item.received_at, item.mailbox,
                    tenant, item.mailbox, item.thread_id, item.message_id, item.received_at, item.mailbox, item.sender_domain,
                ),
            )
            row = await cur.fetchone()
            if row is None:
                return SenderHistory(0, 0)
            return SenderHistory(from_sender_before=int(row[0]), from_domain_recent=int(row[1]), thread_before=int(row[2]), thread_from_domain=int(row[3]))

    async def decide(
        self,
        tenant: str,
        mailbox: str,
        message_id: str,
        *,
        to: Status,
        risk: Risk,
        flags: Sequence[str],
        category: Category | None,
        labels: Sequence[str],
        route: tuple[str, str] | None,
        reason: str | None,
    ) -> bool:
        if to not in _DECIDED_TO:
            raise ValueError(f"a pass decides to one of {_DECIDED_TO}, not {to!r}")
        domain, playbook = route if route else (None, None)
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE mail_items SET status = %s, risk = %s, flags = %s, category = %s, labels = %s, route_domain = %s, route_playbook = %s, reason = %s, decided_at = now() "
                "WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'new'",
                (to, risk, list(flags), category, list(labels), domain, playbook, reason, tenant, mailbox, message_id),
            )
            return cur.rowcount > 0

    async def failed_attempt(self, tenant: str, mailbox: str, message_id: str) -> int:
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE mail_items SET attempts = attempts + 1 WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'new' RETURNING attempts",
                (tenant, mailbox, message_id),
            )
            row = await cur.fetchone()
            return 0 if row is None else int(row[0])

    async def settle(self, tenant: str, mailbox: str, message_id: str, *, to: Status, reason: str | None = None) -> bool:
        if to not in _SETTLED_TO:
            raise ValueError(f"a started message settles to one of {_SETTLED_TO}, not {to!r}")
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE mail_items SET status = %s, reason = COALESCE(%s, reason), decided_at = now() "
                "WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'ready'",
                (to, reason, tenant, mailbox, message_id),
            )
            return cur.rowcount > 0

    async def route_of(self, tenant: str, mailbox: str, message_id: str) -> tuple[str, str] | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT route_domain, route_playbook FROM mail_items WHERE tenant = %s AND mailbox = %s AND message_id = %s AND status = 'ready'",
                (tenant, mailbox, message_id),
            )
            row = await cur.fetchone()
            return None if row is None or row[0] is None or row[1] is None else (row[0], row[1])

    async def item(self, tenant: str, message_id: str) -> MailItem | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                f"SELECT {_ITEM_COLUMNS} FROM mail_items WHERE tenant = %s AND message_id = %s ORDER BY received_at DESC NULLS LAST LIMIT 1", (tenant, message_id)
            )
            row = await cur.fetchone()
            return None if row is None else _item(row)

    async def subjects(self, tenant: str, message_ids: Sequence[str]) -> dict[str, str]:
        if not message_ids:
            return {}
        async with get_connection() as conn:
            # The newest row of an id, as `item` picks it: two mailboxes of one tenant can hold the same source id.
            cur = await conn.execute(
                "SELECT DISTINCT ON (message_id) message_id, subject FROM mail_items WHERE tenant = %s AND message_id = ANY(%s) ORDER BY message_id, received_at DESC NULLS LAST",
                (tenant, list(message_ids)),
            )
            return {row[0]: row[1] or "" for row in await cur.fetchall()}

    async def count_similar(self, tenant: str, category: str, *, since: datetime, exclude: str) -> int:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT count(*) FROM mail_items WHERE tenant = %s AND category = %s AND fetched_at IS NOT NULL AND received_at >= %s AND message_id <> %s",
                (tenant, category, since, exclude),
            )
            row = await cur.fetchone()
            return 0 if row is None else int(row[0])

    async def forget_before(self, tenant: str, mailbox: str, cutoff: datetime, limit: int) -> int:
        async with get_connection() as conn:
            cur = await conn.execute(
                "DELETE FROM mail_items WHERE ctid IN ("
                "SELECT ctid FROM mail_items WHERE tenant = %s AND mailbox = %s AND coalesce(received_at, created_at) < %s "
                "ORDER BY coalesce(received_at, created_at) LIMIT %s)",
                (tenant, mailbox, cutoff, limit),
            )
            return max(cur.rowcount, 0)

    async def awaiting_reply(self, tenant: str, mailbox: str, *, since: datetime, limit: int) -> list[AwaitingReply]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT message_id, thread_id, received_at FROM mail_items WHERE tenant = %s AND mailbox = %s AND status = 'routed' AND replied_at IS NULL "
                "AND thread_id IS NOT NULL AND received_at >= %s ORDER BY received_at, seq LIMIT %s",
                (tenant, mailbox, since, limit),
            )
            return [AwaitingReply(message_id=row[0], thread_id=row[1], received_at=row[2]) for row in await cur.fetchall()]

    async def mark_replied(self, tenant: str, mailbox: str, message_ids: Sequence[str], *, at: datetime) -> int:
        if not message_ids:
            return 0
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE mail_items SET replied_at = %s WHERE tenant = %s AND mailbox = %s AND message_id = ANY(%s) AND replied_at IS NULL",
                (at, tenant, mailbox, list(message_ids)),
            )
            return cur.rowcount

    async def week_overview(
        self, tenant: str, since: datetime, *, unplaced_limit: int, unanswered_before: datetime | None = None, unanswered_limit: int = 10
    ) -> WeekOverview:
        base = "FROM mail_items WHERE tenant = %s AND fetched_at IS NOT NULL AND received_at >= %s"
        async with get_connection() as conn:
            grouped: dict[str, dict[str, int]] = {}
            for name, expression in (("category", "coalesce(category, 'unclassified')"), ("status", "status"), ("risk", "coalesce(risk, 'undecided')")):
                cur = await conn.execute(f"SELECT {expression}, count(*) {base} GROUP BY 1 ORDER BY 2 DESC, 1", (tenant, since))
                grouped[name] = {row[0]: int(row[1]) for row in await cur.fetchall()}
            cur = await conn.execute(f"SELECT (received_at AT TIME ZONE 'UTC')::date AS day, count(*) {base} GROUP BY 1 ORDER BY 1", (tenant, since))
            by_day = tuple((row[0], int(row[1])) for row in await cur.fetchall())
            cur = await conn.execute(
                f"SELECT message_id, category, reason, received_at {base} AND status = 'unplaced' ORDER BY received_at DESC, seq DESC LIMIT %s", (tenant, since, unplaced_limit)
            )
            unplaced = tuple(UnplacedItem(message_id=row[0], category=row[1], reason=row[2], received_at=row[3]) for row in await cur.fetchall())
            unanswered: tuple[UnansweredItem, ...] = ()
            unanswered_total = 0
            if unanswered_before is not None:
                # The full count rides on every row (a window over the rows before LIMIT): one statement, the same snapshot as the list.
                cur = await conn.execute(
                    f"SELECT message_id, category, received_at, count(*) OVER () {base} AND status = 'routed' AND replied_at IS NULL AND thread_id IS NOT NULL "
                    "AND received_at < %s ORDER BY received_at, seq LIMIT %s",
                    (tenant, since, unanswered_before, unanswered_limit),
                )
                rows = await cur.fetchall()
                unanswered = tuple(UnansweredItem(message_id=row[0], category=row[1], received_at=row[2]) for row in rows)
                unanswered_total = int(rows[0][3]) if rows else 0
        return WeekOverview(
            since=since, total=sum(grouped["status"].values()), by_category=grouped["category"], by_status=grouped["status"], by_risk=grouped["risk"], by_day=by_day, unplaced=unplaced,
            unanswered=unanswered, unanswered_total=unanswered_total,
        )

    @staticmethod
    def _sender(row: tuple[Any, ...]) -> SenderSummary:
        return SenderSummary(
            sender=row[0], in_window=int(row[1]), before_window=int(row[2]), risky=int(row[3]), first_received=row[4], last_received=row[5], categories=tuple(sorted(row[6] or ()))
        )

    # One statement for both reads: the window's count, the earlier count, the risky count over everything kept, the span, and the kinds sent inside the window.
    _SENDER_COLUMNS = (
        "sender, count(*) FILTER (WHERE received_at >= %s), count(*) FILTER (WHERE received_at < %s), count(*) FILTER (WHERE risk IN ('suspicious', 'hostile')), "
        "min(received_at), max(received_at), array_agg(DISTINCT category) FILTER (WHERE received_at >= %s AND category IS NOT NULL)"
    )

    async def repeat_senders(self, tenant: str, since: datetime, *, min_messages: int, limit: int) -> list[SenderSummary]:
        async with get_connection() as conn:
            cur = await conn.execute(
                f"SELECT {self._SENDER_COLUMNS} FROM mail_items WHERE tenant = %s AND fetched_at IS NOT NULL AND sender <> '' GROUP BY sender "
                "HAVING count(*) FILTER (WHERE received_at >= %s) >= %s ORDER BY 2 DESC, 1 LIMIT %s",
                (since, since, since, tenant, since, min_messages, limit),
            )
            return [self._sender(row) for row in await cur.fetchall()]

    async def sender_summary(self, tenant: str, sender: str, since: datetime) -> SenderSummary | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                f"SELECT {self._SENDER_COLUMNS} FROM mail_items WHERE tenant = %s AND fetched_at IS NOT NULL AND sender = %s GROUP BY sender",
                (since, since, since, tenant, sender),
            )
            row = await cur.fetchone()
            return None if row is None else self._sender(row)
