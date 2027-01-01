"""Where knowledge pages, their facts and the documents they came from are kept (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224).

What a fact must pass, how a page is put together and who may see one are the application's (`app/core/knowledge_pages.py`, `app/knowledge/`); this is only where the rows live
(`app/adapters/outbound/postgres/knowledge_pages.py`). Every method takes the tenant and filters on it inside the statement (constitution Principle I). A method that changes
several rows changes all of them or none. Methods raise when the store cannot be reached.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol

from app.ports.slot import Slot

# waiting: nobody decided. accepted: on its page. rejected: a person said no, and the same sentence is never offered again. replaced: a newer accepted fact took its place.
# repeat: another document says the same as `other_id`; it adds a source to that fact and needs no decision.
FactState = Literal["waiting", "accepted", "rejected", "replaced", "repeat"]
Relation = Literal["new", "same", "replaces", "conflicts"]
Decision = Literal["accept", "reject", "reopen"]


@dataclass(frozen=True)
class Fact:
    id: str
    page_id: str
    page_title: str
    statement: str
    state: FactState
    relation: Relation = "new"
    other_id: str | None = None  # the known fact `relation` is about
    document_id: str | None = None  # None: a person said it
    source: str | None = None
    document_title: str | None = None
    quote: str | None = None  # the document's own words, copied by code
    sentence: int | None = None  # where in the document the quote starts
    effective_on: date | None = None  # a date the quote itself names
    said_by: str | None = None  # who stated it, for a fact no document holds
    replaced_by: str | None = None
    gone: bool = False  # accepted, and the newest version of its document no longer says it: off the page until a person decides
    domains: tuple[str, ...] | None = None
    created_at: datetime | None = None


@dataclass(frozen=True)
class Page:
    id: str
    title: str
    domains: tuple[str, ...] | None  # exactly its documents' tags; None is untagged, the team's
    published_version: int | None = None
    indexed_version: int | None = None
    question: str | None = None  # the question it was started from
    accepted: int = 0
    waiting: int = 0
    conflicts: int = 0
    gone: int = 0
    unsourced: int = 0
    unpublished_changes: bool = False
    published_title: str | None = None  # what a reader sees: a new title is a draft until the page is published again
    updated_at: datetime | None = None


@dataclass(frozen=True)
class PageVersion:
    page_id: str
    version: int
    title: str
    lines: list[dict[str, Any]]  # what `page_lines` made: a snapshot, so a published page changes only when it is published again
    published_by: str
    published_at: datetime
    reason: str


@dataclass(frozen=True)
class PageLink:
    """Two pages that belong together: some document says something on both, or a fact of one contradicts or changes a fact of the other."""

    a: str
    b: str
    documents: tuple[str, ...] = ()  # titles
    conflicts: int = 0


@dataclass(frozen=True)
class KnowledgeDocument:
    """One version of a document, as the reading job sees it."""

    id: str
    tenant: str
    source: str
    title: str
    domains: tuple[str, ...] | None
    sentences: list[str]
    uploaded_by: str
    status: Literal["waiting", "reading", "read", "failed"] = "waiting"
    attempts: int = 0
    queued_at: datetime | None = None
    read_at: datetime | None = None
    superseded_by: str | None = None
    replaces: str | None = None  # the version before it
    facts: int = 0
    dropped: int = 0  # what the model proposed and the checks refused
    unread: int = 0  # sentences past the limit, which nobody read
    error: str | None = None
    starts: list[int] = field(default_factory=list)  # the sentences that begin a line of their own; empty for a document kept before this was


@dataclass(frozen=True)
class NewFact:
    """A fact that passed every check, ready to be stored as waiting (or as a repeat)."""

    id: str
    statement: str
    quote: str
    sentence: int
    page_title: str
    page_id: str | None = None  # an existing page; None makes or finds the one called `page_title`
    relation: Relation = "new"
    other_id: str | None = None
    effective_on: date | None = None


@dataclass(frozen=True)
class Registered:
    """What storing a document version did at once, before any model read it."""

    read_it: bool  # there is something to read; False for the same bytes again, or for an upload older than the one in place
    pages_changed: list[str] = field(default_factory=list)  # published pages that quoted what is no longer there
    facts_removed: list[str] = field(default_factory=list)


class KnowledgeStore(Protocol):
    async def register_document(self, doc: KnowledgeDocument, *, digest: str) -> Registered:
        """Keeps `doc` as the newest version of its source. In one transaction: a fact whose words are still in it moves to it, an accepted one whose words are not is marked
        `gone`, an undecided one is dropped. When the audience changed, every fact of the old version is dropped, since its page may be read by more people than the document."""
        ...

    async def claim_document(self, *, lease_seconds: int, max_attempts: int) -> KnowledgeDocument | None:
        """The oldest document waiting to be read, taken for `lease_seconds`; also one whose reader died. One past `max_attempts` is marked failed instead. Never
        one of a tenant that has a document being read: the second would not be compared with the facts of the first."""
        ...

    async def finish_document(self, doc: KnowledgeDocument, facts: Sequence[NewFact], *, dropped: int) -> list[Fact]:
        """Stores what was read, once: nothing when `doc` was superseded, deleted or already finished. Pages it needs are made here, unpublished. Returns the stored facts."""
        ...

    async def release_document(self, doc: KnowledgeDocument, *, error: str, failed: bool) -> None:
        """Gives a document back after a failed attempt, to be tried again, or marks it failed for good."""
        ...

    async def forget_source(self, tenant: str, source: str) -> Registered:
        """Removes every version of a source and every fact from it, and every page version that quoted one. A repeat of a removed fact waits for a decision of its own."""
        ...

    async def documents(self, tenant: str, limit: int, *, document_id: str | None = None) -> list[KnowledgeDocument]:
        """The newest version of each source, latest first, without its sentences; only one when it is named."""
        ...

    async def texts(self, tenant: str, document_ids: Sequence[str]) -> dict[str, KnowledgeDocument]:
        """The newest version of each document, with its sentences, under the id asked for: a published page names the version it was read from, which may have been replaced since."""
        ...

    async def pages(self, tenant: str) -> list[Page]:
        ...

    async def links(self, tenant: str) -> list[PageLink]:
        """Every pair of pages that share a document or a waiting contradiction. Worked out from the facts each time: a stored copy would be a second truth."""
        ...

    async def page(self, tenant: str, page_id: str) -> Page | None:
        ...

    async def create_page(self, tenant: str, page_id: str, title: str, domains: Sequence[str] | None, question: str | None) -> Page:
        """The page of this audience with this title (any capitals), made when there is none."""
        ...

    async def rename_page(self, tenant: str, page_id: str, title: str) -> bool:
        """False when there is no such page, or another page of its audience has the title."""
        ...

    async def facts(self, tenant: str, *, page_id: str | None = None, ids: Sequence[str] | None = None, source: str | None = None, states: Sequence[FactState] | None = None,
                    undecided: bool = False, limit: int = 1000) -> list[Fact]:
        """Facts, oldest first. Every filter given narrows. `undecided`: only what waits for a person, a `gone` line of a page included."""
        ...

    async def add_person_fact(self, tenant: str, fact_id: str, page_id: str, statement: str, said_by: str, *, quote: str | None, state: FactState, relation: Relation = "new", other_id: str | None = None) -> bool:
        """A fact a person stated, and the known one it changes or contradicts. False when the page does not exist or the fact is already there."""
        ...

    async def decide(self, tenant: str, fact_id: str, decision: Decision, *, by: str, statement: str | None, page_id: str | None, replaces: bool) -> Fact | None:
        """One person's decision, logged with their name. None when the fact is not in a state the decision applies to (someone else decided first), and nothing changes."""
        ...

    async def publish(self, tenant: str, page_id: str, *, title: str, lines: Sequence[dict[str, Any]], by: str, reason: str, expected: int | None) -> PageVersion | None:
        """The next version. None when the published version is no longer `expected`: someone published meanwhile."""
        ...

    async def unpublish(self, tenant: str, page_id: str, *, by: str) -> bool:
        ...

    async def version(self, tenant: str, page_id: str, version: int | None = None) -> PageVersion | None:
        """A version; the published one when none is named."""
        ...

    async def published(self, tenant: str) -> list[PageVersion]:
        """What every published page says now, by title."""
        ...

    async def versions(self, tenant: str, page_id: str, limit: int) -> list[PageVersion]:
        ...

    async def set_indexed(self, tenant: str, page_id: str, version: int | None) -> None:
        ...

    async def pages_to_index(self, limit: int) -> list[tuple[str, Page]]:
        """`(tenant, page)` of every tenant whose search copy is not its published version. Only the worker's repair loop asks across tenants, and it acts on each inside its own."""
        ...


knowledge_store: Slot[KnowledgeStore] = Slot("knowledge_store", KnowledgeStore)
