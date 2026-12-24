"""The team mailbox's two ports (specs/033): where mail comes from, and where the watcher keeps what it decided.

`MailSource` is READ-ONLY by contract: nothing in it sends, labels, archives or deletes (the Gmail adapter asks for the `gmail.readonly` scope, so the provider refuses a write
even if a bug tried one). It hands back message ids after a cursor, then one message at a time; reading a message is a separate call so the watcher persists the ids and
advances the cursor BEFORE it spends time on bodies: a crash or a flood loses nothing, because an id in the table is a message still to fetch.

`MailStore` keeps `mail_items` and `mail_cursors` (postgres-init/32-mail-items.sql). Every method takes the tenant and filters on it inside the statement (constitution
Principle I). A message's status moves forward only, by compare-and-set: `decide` and `settle` change a row only from the status the caller names, so two passes (or a
rerun) cannot decide one message twice (Principle IV).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Protocol

from app.ports.slot import Slot

# What a pass may decide about a message. `new` is stored and unread or undecided; `ready` is decided to start a run; the rest are final.
Status = Literal["new", "ready", "routed", "alerted", "unplaced", "skipped"]
# What the checks make of it (app/mailbox/checks.py). `hostile` starts nothing.
Risk = Literal["clean", "suspicious", "hostile"]
# What the classifier may answer: a closed vocabulary, validated before anything uses it.
Category = Literal["complaint", "outage", "lead", "vendor_bank_change", "vendor_billing", "other"]
CATEGORIES: tuple[str, ...] = ("complaint", "outage", "lead", "vendor_bank_change", "vendor_billing", "other")


class MailSourceError(RuntimeError):
    """The source could not be read. The text is written to be shown to a person: it names a status or a failure's class, never a credential."""


class MailNotConfiguredError(MailSourceError):
    """No credentials for the source: the deployment did not set the mailbox up. Not a failure of the source."""


@dataclass(frozen=True)
class Attachment:
    name: str
    content_type: str
    size: int


@dataclass(frozen=True)
class Link:
    text: str  # what a reader sees
    href: str  # where it goes


@dataclass(frozen=True)
class MailMessage:
    message_id: str  # the source's own id; the run's `ref`
    thread_id: str
    received_at: datetime
    sender: str  # the address only, lower-case ("" when the header held none)
    reply_to: str | None  # the address only, lower-case
    subject: str
    text: str  # plain text; the source reduces an HTML-only message to its text
    links: tuple[Link, ...]
    attachments: tuple[Attachment, ...]  # named, never fetched
    auth: Mapping[str, str]  # "spf" | "dkim" | "dmarc" -> the verdict word the receiving server wrote ("pass", "fail", ...); a key it did not write is absent: unknown, not failed
    # Read for the checks only, never stored (specs/034): the display name is the easiest thing to forge, so it is compared, not kept.
    sender_name: str = ""
    hidden_text: bool = False  # the HTML had text a reader cannot see (display:none, zero size, ...); it is NOT in `text`
    automatic: str | None = None  # why the source thinks no person wrote it (a closed word: `auto_submitted`, `precedence`, `autoreply`, `report`, `daemon`); None for a person's


@dataclass(frozen=True)
class MailIds:
    """What is new: ids oldest first, the cursor to pass next time, and whether the source had to scan a time window because it no longer had the cursor."""

    ids: tuple[str, ...]
    cursor: str
    resynced: bool = False


class MailSource(Protocol):
    async def list_new(self, cursor: str | None, *, since: datetime) -> MailIds:
        """Ids of the messages that arrived after `cursor`, oldest first. With no cursor, or a cursor the source no longer has (`resynced` says so), the messages
        received after `since`. The cursor returned covers exactly the ids returned. Raises `MailSourceError`; `MailNotConfiguredError` when there are no credentials."""
        ...

    async def get(self, message_id: str) -> MailMessage | None:
        """One message, or None when it no longer exists (the sender recalled it, the owner deleted it). Raises `MailSourceError`."""
        ...

    async def sent_thread_ids(self, *, since: datetime) -> frozenset[str]:
        """The threads the mailbox ITSELF sent a message in after `since`: its own Sent folder, read like the inbox (nothing is sent or marked). This is how a read-only watcher
        learns that the team answered a message: a reply from the mailbox lands in the message's thread. Raises `MailSourceError`."""
        ...


mail_source: Slot[MailSource] = Slot("mail_source", MailSource)


@dataclass(frozen=True)
class MailItem:
    """A stored message as the agent's tools and the checks read it. Never the source's own object: only what was kept."""

    message_id: str
    mailbox: str
    status: Status
    received_at: datetime | None
    sender: str
    sender_domain: str
    reply_to: str | None
    subject: str
    body: str
    body_truncated: bool
    attachments: tuple[Attachment, ...]
    risk: Risk | None
    flags: tuple[str, ...]
    category: Category | None
    labels: tuple[str, ...]
    fetched: bool
    thread_id: str | None = None


@dataclass(frozen=True)
class SenderHistory:
    """What the table already knew when a message arrived, for three checks: a first-time sender, a spike from one sender domain, and a new domain in a known thread."""

    from_sender_before: int  # earlier fetched messages from this exact address
    from_domain_recent: int  # messages from this domain received in the hour before this one (this one excluded)
    thread_before: int = 0  # earlier fetched messages in this message's thread from anyone but the mailbox itself
    thread_from_domain: int = 0  # of those, the ones from this message's sender domain


@dataclass(frozen=True)
class UnplacedItem:
    """A message no run was started for (no route, or the classifier failed three times). Only closed words and ids: nothing the sender wrote."""

    message_id: str
    category: Category | None
    reason: str | None
    received_at: datetime


@dataclass(frozen=True)
class AwaitingReply:
    """A message a run was started for whose thread has no reply from the mailbox yet, as the watcher checks it against the Sent folder."""

    message_id: str
    thread_id: str
    received_at: datetime


@dataclass(frozen=True)
class UnansweredItem:
    """A message a run was started for that nobody answered from the mailbox in time. Ids and closed words only."""

    message_id: str
    category: Category | None
    received_at: datetime


@dataclass(frozen=True)
class WeekOverview:
    """The mailbox over a window, as counts. Every key is a closed word the code wrote (a category, a status, a risk): no sender text is in it."""

    since: datetime
    total: int
    by_category: Mapping[str, int]  # "unclassified" for a message the classifier never answered for
    by_status: Mapping[str, int]
    by_risk: Mapping[str, int]  # "undecided" for a message not yet checked
    by_day: tuple[tuple[date, int], ...]  # UTC days, oldest first
    unplaced: tuple[UnplacedItem, ...]  # newest first, at most the limit asked for; `by_status["unplaced"]` is the full count
    unanswered: tuple[UnansweredItem, ...] = ()  # oldest first, at most the limit asked for
    unanswered_total: int = 0  # the full count


@dataclass(frozen=True)
class SenderSummary:
    """One sender's messages relative to a window. The address is text the sender controls: whoever shows it to a model frames it."""

    sender: str
    in_window: int
    before_window: int
    categories: tuple[str, ...]  # the kinds of message they sent inside the window
    risky: int  # messages the checks called suspicious or hostile, over everything kept
    first_received: datetime
    last_received: datetime


class MailStore(Protocol):
    async def cursor(self, tenant: str, mailbox: str) -> str | None: ...

    async def last_received_at(self, tenant: str, mailbox: str) -> datetime | None:
        """The newest `received_at` of a fetched message: where a time-window scan starts when the cursor is lost."""
        ...

    async def add_ids(self, tenant: str, mailbox: str, ids: Sequence[str], cursor: str) -> int:
        """Store each id as a row (status `new`, nothing fetched) that is not there yet and set the cursor, in ONE transaction. Returns how many rows are new."""
        ...

    async def to_fetch(self, tenant: str, mailbox: str, limit: int) -> list[str]:
        """Ids of rows whose message was never fetched, oldest first."""
        ...

    async def save_message(self, tenant: str, mailbox: str, message: MailMessage, *, body: str, body_truncated: bool, flags: Sequence[str]) -> None:
        """Fill the row from the fetched message (the sender's domain is derived here, and its thread is kept for the reply check). `flags` are the checks that need the whole message (its authentication results, links
        and attachments), which the row does not keep; the history checks are added when the message is decided. A row that is not `new` is left alone. The message's
        `sender_name`, `hidden_text` and `automatic` are not kept: the flags carry what the checks made of them."""
        ...

    async def gone(self, tenant: str, mailbox: str, message_id: str) -> None:
        """The source no longer has the message: the row becomes `skipped`, reason `gone`."""
        ...

    async def to_decide(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        """Fetched rows still `new`, oldest first."""
        ...

    async def to_start(self, tenant: str, mailbox: str, limit: int) -> list[MailItem]:
        """Rows `ready`, oldest first (a pass that could not start them, or was cut short, leaves them for the next)."""
        ...

    async def sender_history(self, tenant: str, item: MailItem) -> SenderHistory: ...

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
        """`new` -> `ready`, `alerted`, `unplaced` or `skipped`. False when the row is no longer `new` (another pass got there first)."""
        ...

    async def failed_attempt(self, tenant: str, mailbox: str, message_id: str) -> int:
        """The classifier could not answer: count it, leave the row `new`. Returns the attempts so far."""
        ...

    async def settle(self, tenant: str, mailbox: str, message_id: str, *, to: Status, reason: str | None = None) -> bool:
        """`ready` -> `routed` (or `unplaced`, when the run cannot start). False when the row is no longer `ready`."""
        ...

    async def route_of(self, tenant: str, mailbox: str, message_id: str) -> tuple[str, str] | None:
        """The (domain, playbook) a `ready` row was decided to go to."""
        ...

    async def item(self, tenant: str, message_id: str) -> MailItem | None:
        """One stored message of THIS tenant, by the source's id. Another tenant's id reads as absent."""
        ...

    async def subjects(self, tenant: str, message_ids: Sequence[str]) -> dict[str, str]:
        """The raw subject of each of THIS tenant's stored messages among `message_ids`, in one read; an id with no message (or another tenant's) is absent. For a list that
        names the mail a run is about, not for the agent."""
        ...

    async def count_similar(self, tenant: str, category: str, *, since: datetime, exclude: str) -> int:
        """Fetched messages of this tenant in this category received since `since`, not counting `exclude`."""
        ...

    async def forget_before(self, tenant: str, mailbox: str, cutoff: datetime, limit: int) -> int:
        """Delete rows received before `cutoff` (body included), at most `limit`. Returns how many."""
        ...

    async def awaiting_reply(self, tenant: str, mailbox: str, *, since: datetime, limit: int) -> list[AwaitingReply]:
        """`routed` rows received since `since` whose thread is known and that are not yet marked replied, oldest first."""
        ...

    async def mark_replied(self, tenant: str, mailbox: str, message_ids: Sequence[str], *, at: datetime) -> int:
        """Mark these rows replied (once: a row already marked keeps its first time). Returns how many changed."""
        ...

    async def week_overview(
        self, tenant: str, since: datetime, *, unplaced_limit: int, unanswered_before: datetime | None = None, unanswered_limit: int = 10
    ) -> WeekOverview:
        """What this tenant's fetched messages received since `since` came to: counts by kind, by what the pipeline did with them and by what the checks found, per day, and the
        newest messages that fell through (`unplaced`). With `unanswered_before`, also the `routed` messages received before it that no reply from the mailbox was seen for,
        oldest first (a row with no thread, stored before the reply check existed, is not claimed unanswered). The weekly review reads it (specs/033)."""
        ...

    async def repeat_senders(self, tenant: str, since: datetime, *, min_messages: int, limit: int) -> list[SenderSummary]:
        """The addresses that wrote at least `min_messages` times since `since`, most first, at most `limit`."""
        ...

    async def sender_summary(self, tenant: str, sender: str, since: datetime) -> SenderSummary | None:
        """One address's history over everything kept, relative to `since`; None when the tenant holds nothing from it."""
        ...


mail_store: Slot[MailStore] = Slot("mail_store", MailStore)

# A message the classifier failed on this many times is stopped with the reason `classifier_failed`, so one bad message cannot hold a pass forever.
MAX_ATTEMPTS = 3
