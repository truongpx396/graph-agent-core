"""Fakes for `MailSource` and `MailStore` (`app/ports/outbound/mail.py`), with the store's rules that matter: nothing is read or changed across tenants, a status moves
forward only (compare-and-set), and an id seen twice is one row."""
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.ports.outbound.mail import (
    Attachment,
    AwaitingReply,
    Category,
    MailIds,
    MailItem,
    MailMessage,
    MailSourceError,
    Risk,
    SenderHistory,
    SenderSummary,
    Status,
    UnansweredItem,
    UnplacedItem,
    WeekOverview,
)


class ScriptedMailSource:
    """A mailbox that is a list. The cursor is how many messages the caller has been told about; `lose_cursor` makes the next listing a time-window scan, as Gmail's 404 does."""

    def __init__(self, messages: Sequence[MailMessage] = ()) -> None:
        self.inbox: list[MailMessage] = list(messages)
        self.fail: Exception | None = None
        self.lose_cursor = False
        self.gone: set[str] = set()
        self.listed: list[tuple[str | None, datetime]] = []
        self.fetched: list[str] = []
        self.sent: list[tuple[str, datetime]] = []  # (thread id, when the mailbox sent a message in it)
        self.sent_asked: list[datetime] = []
        self.fail_sent: Exception | None = None

    def deliver(self, *messages: MailMessage) -> None:
        self.inbox.extend(messages)

    async def list_new(self, cursor: str | None, *, since: datetime) -> MailIds:
        self.listed.append((cursor, since))
        if self.fail is not None:
            raise self.fail
        if cursor is None or self.lose_cursor:
            self.lose_cursor = False
            window = [m for m in self.inbox if m.received_at >= since]
            return MailIds(ids=tuple(m.message_id for m in window), cursor=str(len(self.inbox)), resynced=cursor is not None)
        return MailIds(ids=tuple(m.message_id for m in self.inbox[int(cursor):]), cursor=str(len(self.inbox)))

    async def get(self, message_id: str) -> MailMessage | None:
        self.fetched.append(message_id)
        if self.fail is not None and not isinstance(self.fail, MailSourceError):
            raise self.fail
        if message_id in self.gone:
            return None
        return next((m for m in self.inbox if m.message_id == message_id), None)

    def reply(self, thread_id: str, at: datetime) -> None:
        """The team answered from the mailbox: a message in that thread lands in Sent."""
        self.sent.append((thread_id, at))

    async def sent_thread_ids(self, *, since: datetime) -> frozenset[str]:
        self.sent_asked.append(since)
        if self.fail_sent is not None:
            raise self.fail_sent
        return frozenset(thread for thread, at in self.sent if at > since)


class InMemoryMailStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.cursors: dict[tuple[str, str], str] = {}
        self._seq = 0
        self.fail: Exception | None = None

    # -- helpers -------------------------------------------------------------------------------------------------------------------------------------------
    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    @staticmethod
    def _item(row: dict[str, Any]) -> MailItem:
        return MailItem(
            message_id=row["message_id"], mailbox=row["mailbox"], status=row["status"], received_at=row["received_at"], sender=row["sender"], sender_domain=row["sender_domain"],
            reply_to=row["reply_to"], subject=row["subject"], body=row["body"], body_truncated=row["body_truncated"], attachments=tuple(row["attachments"]), risk=row["risk"],
            flags=tuple(row["flags"]), category=row["category"], labels=tuple(row["labels"]), fetched=row["fetched"], thread_id=row["thread_id"],
        )

    def _mine(self, tenant: str, mailbox: str) -> list[dict[str, Any]]:
        return sorted((r for (t, m, _), r in self.rows.items() if t == tenant and m == mailbox), key=lambda r: r["seq"])

    def seed(
        self, tenant: str, message_id: str, *, mailbox: str = "team@example.com", sender: str = "ann@customer.com", subject: str = "", body: str = "", category: Category | None = "complaint",
        status: Status = "routed", risk: Risk = "clean", flags: Sequence[str] = (), labels: Sequence[str] = (), received_at: datetime | None = None,
        thread_id: str | None = None, replied_at: datetime | None = None,
    ) -> None:
        """A row as a finished pass leaves it, for a test that is about what reads the table and not about how it got filled."""
        self._seq += 1
        self.rows[(tenant, mailbox, message_id)] = {
            "message_id": message_id, "mailbox": mailbox, "seq": self._seq, "status": status, "fetched": True, "received_at": received_at or datetime.now(UTC), "sender": sender,
            "sender_domain": sender.rsplit("@", 1)[1] if "@" in sender else "", "reply_to": None, "subject": subject, "body": body, "body_truncated": False, "attachments": [],
            "risk": risk, "flags": list(flags), "category": category, "labels": list(labels), "route": None, "reason": None, "attempts": 0, "created_at": datetime.now(UTC),
            "thread_id": thread_id, "replied_at": replied_at,
        }

    # -- the port ------------------------------------------------------------------------------------------------------------------------------------------
    async def cursor(self, tenant: str, mailbox: str) -> str | None:
        self._check()
        return self.cursors.get((tenant, mailbox))

    async def last_received_at(self, tenant: str, mailbox: str) -> datetime | None:
        self._check()
        times = [r["received_at"] for r in self._mine(tenant, mailbox) if r["fetched"]]
        return max(times) if times else None

    async def add_ids(self, tenant: str, mailbox: str, ids: Sequence[str], cursor: str) -> int:
        self._check()
        added = 0
        for message_id in ids:
            if (tenant, mailbox, message_id) not in self.rows:
                self._seq += 1
                self.rows[(tenant, mailbox, message_id)] = {
                    "message_id": message_id, "mailbox": mailbox, "seq": self._seq, "status": "new", "fetched": False, "received_at": None, "sender": "", "sender_domain": "",
                    "reply_to": None, "subject": "", "body": "", "body_truncated": False, "attachments": [], "risk": None, "flags": [], "category": None, "labels": [],
                    "route": None, "reason": None, "attempts": 0, "created_at": datetime.now(UTC), "thread_id": None, "replied_at": None,
                }
                added += 1
        self.cursors[(tenant, mailbox)] = cursor
        return added

    async def to_fetch(self, tenant: str, mailbox: str, limit: int) -> list[str]:
        self._check()
        return [r["message_id"] for r in self._mine(tenant, mailbox) if r["status"] == "new" and not r["fetched"]][:limit]

    async def save_message(self, tenant: str, mailbox: str, message: MailMessage, *, body: str, body_truncated: bool, flags: Sequence[str]) -> None:
        self._check()
        row = self.rows.get((tenant, mailbox, message.message_id))
        if row is None or row["status"] != "new":
            return
        row.update(
            fetched=True, received_at=message.received_at, sender=message.sender, sender_domain=message.sender.rsplit("@", 1)[1] if "@" in message.sender else "",
            reply_to=message.reply_to, subject=message.subject[:300], body=body, body_truncated=body_truncated,
            attachments=[Attachment(a.name, a.content_type, a.size) for a in message.attachments], flags=list(flags), thread_id=message.thread_id or None,
        )

    async def gone(self, tenant: str, mailbox: str, message_id: str) -> None:
        self._check()
        row = self.rows.get((tenant, mailbox, message_id))
        if row is not None and row["status"] == "new":
            row.update(status="skipped", reason="gone")

    async def to_decide(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        self._check()
        rows = [r for r in self._mine(tenant, mailbox) if r["status"] == "new" and r["fetched"]]
        return [self._item(r) for r in sorted(rows, key=lambda r: (r["received_at"], r["seq"]))][:limit]

    async def to_start(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        self._check()
        rows = [r for r in self._mine(tenant, mailbox) if r["status"] == "ready"]
        return [self._item(r) for r in sorted(rows, key=lambda r: (r["received_at"], r["seq"]))][:limit]

    async def sender_history(self, tenant: str, item: MailItem) -> SenderHistory:
        self._check()
        before = domain_recent = thread_before = thread_from_domain = 0
        for (t, mailbox, message_id), row in self.rows.items():
            if t != tenant or message_id == item.message_id or not row["fetched"] or item.received_at is None:
                continue
            if item.sender and row["sender"] == item.sender and row["received_at"] < item.received_at:
                before += 1
            if item.sender_domain and row["sender_domain"] == item.sender_domain and item.received_at - timedelta(hours=1) < row["received_at"] <= item.received_at:
                domain_recent += 1
            in_thread = mailbox == item.mailbox and item.thread_id is not None and row["thread_id"] == item.thread_id and row["received_at"] < item.received_at
            if in_thread and row["sender"] and row["sender"] != item.mailbox:
                thread_before += 1
                if item.sender_domain and row["sender_domain"] == item.sender_domain:
                    thread_from_domain += 1
        return SenderHistory(from_sender_before=before, from_domain_recent=domain_recent, thread_before=thread_before, thread_from_domain=thread_from_domain)

    async def decide(
        self, tenant: str, mailbox: str, message_id: str, *, to: Status, risk: Risk, flags: Sequence[str], category: Category | None, labels: Sequence[str],
        route: tuple[str, str] | None, reason: str | None,
    ) -> bool:
        self._check()
        if to not in ("ready", "alerted", "unplaced", "skipped"):
            raise ValueError(to)
        row = self.rows.get((tenant, mailbox, message_id))
        if row is None or row["status"] != "new":
            return False
        row.update(status=to, risk=risk, flags=list(flags), category=category, labels=list(labels), route=route, reason=reason)
        return True

    async def failed_attempt(self, tenant: str, mailbox: str, message_id: str) -> int:
        self._check()
        row = self.rows.get((tenant, mailbox, message_id))
        if row is None or row["status"] != "new":
            return 0
        row["attempts"] += 1
        return int(row["attempts"])

    async def settle(self, tenant: str, mailbox: str, message_id: str, *, to: Status, reason: str | None = None) -> bool:
        self._check()
        if to not in ("routed", "unplaced"):
            raise ValueError(to)
        row = self.rows.get((tenant, mailbox, message_id))
        if row is None or row["status"] != "ready":
            return False
        row.update(status=to, reason=reason or row["reason"])
        return True

    async def route_of(self, tenant: str, mailbox: str, message_id: str) -> tuple[str, str] | None:
        self._check()
        row = self.rows.get((tenant, mailbox, message_id))
        return None if row is None or row["status"] != "ready" else row["route"]

    async def item(self, tenant: str, message_id: str) -> MailItem | None:
        self._check()
        found = [r for (t, _, m), r in self.rows.items() if t == tenant and m == message_id]
        return self._item(found[0]) if found else None

    async def subjects(self, tenant: str, message_ids: Sequence[str]) -> dict[str, str]:
        self._check()
        wanted = set(message_ids)
        return {m: r["subject"] for (t, _, m), r in self.rows.items() if t == tenant and m in wanted}

    async def count_similar(self, tenant: str, category: str, *, since: datetime, exclude: str) -> int:
        self._check()
        return sum(
            1 for (t, _, m), r in self.rows.items()
            if t == tenant and r["fetched"] and r["category"] == category and m != exclude and r["received_at"] is not None and r["received_at"] >= since
        )

    async def forget_before(self, tenant: str, mailbox: str, cutoff: datetime, limit: int) -> int:
        self._check()
        old = [k for k, r in sorted(self.rows.items(), key=lambda kv: kv[1]["seq"]) if k[0] == tenant and k[1] == mailbox and (r["received_at"] or r["created_at"]) < cutoff]
        for key in old[:limit]:
            del self.rows[key]
        return len(old[:limit])

    async def awaiting_reply(self, tenant: str, mailbox: str, *, since: datetime, limit: int) -> list[AwaitingReply]:
        self._check()
        rows = [
            r for r in self._mine(tenant, mailbox)
            if r["status"] == "routed" and r["replied_at"] is None and r["thread_id"] and r["received_at"] is not None and r["received_at"] >= since
        ]
        rows.sort(key=lambda r: (r["received_at"], r["seq"]))
        return [AwaitingReply(message_id=r["message_id"], thread_id=r["thread_id"], received_at=r["received_at"]) for r in rows[:limit]]

    async def mark_replied(self, tenant: str, mailbox: str, message_ids: Sequence[str], *, at: datetime) -> int:
        self._check()
        changed = 0
        for message_id in message_ids:
            row = self.rows.get((tenant, mailbox, message_id))
            if row is not None and row["replied_at"] is None:
                row["replied_at"] = at
                changed += 1
        return changed

    async def week_overview(
        self, tenant: str, since: datetime, *, unplaced_limit: int, unanswered_before: datetime | None = None, unanswered_limit: int = 10
    ) -> WeekOverview:
        self._check()
        rows = [r for (t, _, _), r in self.rows.items() if t == tenant and r["fetched"] and r["received_at"] is not None and r["received_at"] >= since]

        def count(key: str, default: str) -> dict[str, int]:
            out: dict[str, int] = {}
            for row in rows:
                out[row[key] or default] = out.get(row[key] or default, 0) + 1
            return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))

        days: dict[Any, int] = {}
        for row in rows:
            days[row["received_at"].astimezone(UTC).date()] = days.get(row["received_at"].astimezone(UTC).date(), 0) + 1
        fell = sorted((r for r in rows if r["status"] == "unplaced"), key=lambda r: (r["received_at"], r["seq"]), reverse=True)[:unplaced_limit]
        waiting = sorted(
            (
                r for r in rows
                if unanswered_before is not None and r["status"] == "routed" and r["replied_at"] is None and r["thread_id"] and r["received_at"] < unanswered_before
            ),
            key=lambda r: (r["received_at"], r["seq"]),
        )
        return WeekOverview(
            since=since, total=len(rows), by_category=count("category", "unclassified"), by_status=count("status", "?"), by_risk=count("risk", "undecided"), by_day=tuple(sorted(days.items())),
            unplaced=tuple(UnplacedItem(message_id=r["message_id"], category=r["category"], reason=r["reason"], received_at=r["received_at"]) for r in fell),
            unanswered=tuple(UnansweredItem(message_id=r["message_id"], category=r["category"], received_at=r["received_at"]) for r in waiting[:unanswered_limit]),
            unanswered_total=len(waiting),
        )

    def _summary(self, tenant: str, sender: str, since: datetime) -> SenderSummary | None:
        rows = [r for (t, _, _), r in self.rows.items() if t == tenant and r["fetched"] and r["sender"] == sender and r["received_at"] is not None]
        if not rows:
            return None
        inside = [r for r in rows if r["received_at"] >= since]
        return SenderSummary(
            sender=sender, in_window=len(inside), before_window=sum(1 for r in rows if r["received_at"] < since), categories=tuple(sorted({r["category"] for r in inside if r["category"]})),
            risky=sum(1 for r in rows if r["risk"] in ("suspicious", "hostile")), first_received=min(r["received_at"] for r in rows), last_received=max(r["received_at"] for r in rows),
        )

    async def repeat_senders(self, tenant: str, since: datetime, *, min_messages: int, limit: int) -> list[SenderSummary]:
        self._check()
        senders = {r["sender"] for (t, _, _), r in self.rows.items() if t == tenant and r["fetched"] and r["sender"]}
        found = [s for s in (self._summary(tenant, sender, since) for sender in senders) if s is not None and s.in_window >= min_messages]
        return sorted(found, key=lambda s: (-s.in_window, s.sender))[:limit]

    async def sender_summary(self, tenant: str, sender: str, since: datetime) -> SenderSummary | None:
        self._check()
        return self._summary(tenant, sender, since)

