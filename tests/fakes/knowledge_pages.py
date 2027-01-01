"""An in-memory `KnowledgeStore` (`app/ports/outbound/knowledge_pages.py`). `tests/knowledge/store_cases.py` holds it and the Postgres adapter to the same cases."""
import itertools
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.knowledge_pages import page_lines, still_says, without
from app.ports.outbound.knowledge_pages import (
    Fact,
    KnowledgeDocument,
    Page,
    PageLink,
    PageVersion,
    Registered,
)


class InMemoryKnowledgeStore:
    def __init__(self) -> None:
        self.docs: dict[tuple[str, str], KnowledgeDocument] = {}
        self.digests: dict[tuple[str, str], str] = {}
        self.wait_until: dict[tuple[str, str], datetime] = {}
        self.page_rows: dict[tuple[str, str], Page] = {}
        self.fact_rows: dict[tuple[str, str], Fact] = {}
        self.version_rows: dict[tuple[str, str], list[PageVersion]] = {}
        self.last: dict[tuple[str, str], int] = {}
        self.decisions: list[tuple[str, str, str, str]] = []
        self._tick = itertools.count()

    def _now(self) -> datetime:
        return datetime(2026, 12, 31, tzinfo=UTC) + timedelta(seconds=next(self._tick))

    def _newest(self, tenant: str, source: str) -> KnowledgeDocument | None:
        return next((d for (t, _), d in self.docs.items() if t == tenant and d.source == source and d.superseded_by is None), None)

    async def register_document(self, doc: KnowledgeDocument, *, digest: str) -> Registered:
        doc = replace(doc, queued_at=doc.queued_at or self._now())
        old = self._newest(doc.tenant, doc.source)
        self_key = (doc.tenant, doc.id)
        if old is not None:
            same = old.domains == doc.domains
            if old.id == doc.id or old.queued_at > doc.queued_at or (self.digests[doc.tenant, old.id] == digest and same):
                return Registered(read_it=False)
            self.docs[doc.tenant, old.id] = replace(old, superseded_by=doc.id, sentences=[], starts=[])
        self.docs[self_key], self.digests[self_key] = replace(doc, replaces=old.id if old else None), digest
        if old is None:
            return Registered(read_it=True)
        gone, removed = [], []
        for key, f in list(self.fact_rows.items()):
            if key[0] != doc.tenant or f.source != doc.source:
                continue
            at = still_says(f.quote, doc.sentences) if same else None
            if at is not None:
                self.fact_rows[key] = replace(f, document_id=doc.id, sentence=at, gone=False)
            elif not same or f.state in ("waiting", "repeat"):
                removed.append(f.id)
            elif f.state == "accepted":
                gone.append(f.id)
                self.fact_rows[key] = replace(f, gone=True)
        pages = self._withdraw(doc.tenant, [*gone, *removed], "A new version of a document no longer says it")
        self._remove(doc.tenant, removed)
        return Registered(read_it=True, pages_changed=pages, facts_removed=removed)

    def _withdraw(self, tenant: str, ids: list[str], reason: str) -> list[str]:
        changed = []
        for (t, page_id), page in list(self.page_rows.items()):
            version = self._version(tenant, page_id, page.published_version) if t == tenant else None
            if version is None or not any(i in str(version.lines) for i in ids):
                continue
            lines = without(version.lines, set(ids))
            self._add_version(tenant, page_id, version.title, lines, "system", reason, published=bool(lines))
            changed.append(page_id)
        return changed

    def _add_version(self, tenant: str, page_id: str, title: str, lines: list[dict[str, Any]], by: str, reason: str, *, published: bool) -> PageVersion:
        key = (tenant, page_id)
        self.last[key] = self.last.get(key, 0) + 1
        made = PageVersion(page_id, self.last[key], title, list(lines), by, self._now(), reason)
        self.version_rows.setdefault(key, []).append(made)
        self.page_rows[key] = replace(self.page_rows[key], published_version=made.version if published else None)
        return made

    def _remove(self, tenant: str, ids: list[str]) -> None:
        for key, f in list(self.fact_rows.items()):
            if key[0] != tenant:
                continue
            if f.id in ids:
                del self.fact_rows[key]
                continue
            if f.other_id in ids:
                f = replace(f, state="waiting" if f.state == "repeat" else f.state, relation="new", other_id=None)
            if f.replaced_by in ids and f.state == "replaced":
                f = replace(f, state="rejected", replaced_by=None)
            self.fact_rows[key] = f
        for key, versions in self.version_rows.items():
            if key[0] == tenant:
                self.version_rows[key] = [v for v in versions if not any(i in str(v.lines) for i in ids)]
        self._drop_empty(tenant)

    def _drop_empty(self, tenant: str) -> None:
        used = {f.page_id for (t, _), f in self.fact_rows.items() if t == tenant}
        for key, p in list(self.page_rows.items()):
            if key[0] == tenant and p.id not in used and p.published_version is None and p.indexed_version is None and p.question is None and key not in self.last:
                del self.page_rows[key]

    async def claim_document(self, *, lease_seconds: int, max_attempts: int) -> KnowledgeDocument | None:
        waiting = [d for k, d in self.docs.items() if d.superseded_by is None and d.status == "waiting" and k not in self.wait_until
                   and not any(r.tenant == d.tenant and r.status == "reading" and r.superseded_by is None for r in self.docs.values())]
        if not waiting:
            return None
        doc = min(waiting, key=lambda d: d.queued_at)
        self.docs[doc.tenant, doc.id] = doc = replace(doc, status="reading", attempts=doc.attempts + 1)
        return doc

    async def finish_document(self, doc, facts, *, dropped):
        key = (doc.tenant, doc.id)
        now = self.docs.get(key)
        if now is None or now.status != "reading" or now.attempts != doc.attempts or now.superseded_by is not None:
            return []
        self.docs[key] = replace(now, status="read", read_at=self._now(), dropped=dropped, error=None)
        for f in facts:
            page = self.page_rows.get((doc.tenant, f.page_id or ""))
            page_id = page.id if page is not None and page.domains == doc.domains else self._find_or_make(doc.tenant, f.id, f.page_title, doc.domains, None)
            other = self.fact_rows.get((doc.tenant, f.other_id or ""))
            known = other is not None and other.state in ("waiting", "accepted")
            relation = f.relation if known else "new"
            self.fact_rows.setdefault((doc.tenant, f.id), Fact(
                id=f.id, page_id=page_id, page_title="", statement=f.statement, state="repeat" if relation == "same" else "waiting", relation=relation, other_id=f.other_id if known else None,
                document_id=doc.id, source=doc.source, quote=f.quote, sentence=f.sentence, effective_on=f.effective_on, created_at=self._now(),
            ))
        self._drop_empty(doc.tenant)
        return await self.facts(doc.tenant, ids=[f.id for f in facts])

    def _find_or_make(self, tenant, page_id, title, domains, question) -> str:
        found = next((k for k, p in self.page_rows.items() if k[0] == tenant and p.title.lower() == title.lower() and p.domains == domains), None)
        if found is None:
            found = (tenant, page_id)
            self.page_rows[found] = Page(id=page_id, title=title, domains=domains, question=question, updated_at=self._now())
        elif self.page_rows[found].question is None:
            self.page_rows[found] = replace(self.page_rows[found], question=question)
        return found[1]

    async def release_document(self, doc, *, error, failed):
        key = (doc.tenant, doc.id)
        self.docs[key] = replace(self.docs[key], status="failed" if failed else "waiting", error=error)
        if not failed:
            self.wait_until[key] = self._now()

    async def forget_source(self, tenant, source):
        ids = [f.id for (t, _), f in self.fact_rows.items() if t == tenant and f.source == source]
        pages = self._withdraw(tenant, ids, "A document was deleted")
        self._remove(tenant, ids)
        self.docs = {k: d for k, d in self.docs.items() if not (k[0] == tenant and d.source == source)}
        self._drop_empty(tenant)
        return Registered(read_it=False, pages_changed=pages, facts_removed=ids)

    async def documents(self, tenant, limit, *, document_id=None):
        found = [replace(d, sentences=[], facts=sum(f.document_id == d.id for f in self.fact_rows.values())) for (t, _), d in self.docs.items() if t == tenant and d.superseded_by is None and document_id in (None, d.id)]
        return sorted(found, key=lambda d: d.queued_at, reverse=True)[:limit]

    async def texts(self, tenant, document_ids):
        asked = {i: self._newest(tenant, self.docs[tenant, i].source) for i in document_ids if (tenant, i) in self.docs}
        return {i: d for i, d in asked.items() if d is not None}

    def _counted(self, tenant: str, page: Page) -> Page:
        facts = [f for (t, _), f in self.fact_rows.items() if t == tenant and f.page_id == page.id]
        on = [f for f in facts if f.state == "accepted" and not f.gone]
        published = self._version(tenant, page.id, page.published_version)
        said = {(line["fact_id"], line["statement"]) for line in published.lines} if published else set()
        return replace(
            page, accepted=len(on), waiting=sum(f.state == "waiting" for f in facts), conflicts=sum(f.state == "waiting" and f.relation in ("conflicts", "replaces") for f in facts),
            gone=sum(f.state == "accepted" and f.gone for f in facts), unsourced=sum(f.document_id is None for f in on),
            unpublished_changes=said != {(f.id, f.statement) for f in on} or bool(published and published.title != page.title),
            published_title=published.title if published else None,
        )

    async def pages(self, tenant):
        return sorted((self._counted(t, p) for (t, _), p in self.page_rows.items() if t == tenant), key=lambda p: p.title.lower())

    async def links(self, tenant):
        facts, titles = [f for (t, _), f in self.fact_rows.items() if t == tenant], {d.source: d.title for (t, _), d in self.docs.items() if t == tenant and d.superseded_by is None}
        on: dict[str, set[str]] = {}
        for f in facts:
            if f.source and not f.gone and f.state in ("waiting", "accepted", "repeat"):
                on.setdefault(f.page_id, set()).add(titles[f.source])
        apart = [tuple(sorted((f.page_id, self.fact_rows[tenant, f.other_id].page_id))) for f in facts if f.state == "waiting" and f.relation in ("replaces", "conflicts") and (tenant, f.other_id) in self.fact_rows]
        pages = sorted({f.page_id for f in facts})
        pairs = [PageLink(a, b, tuple(sorted(on.get(a, set()) & on.get(b, set()))), apart.count((a, b))) for a in pages for b in pages if a < b]
        return [p for p in pairs if p.documents or p.conflicts]

    async def page(self, tenant, page_id):
        page = self.page_rows.get((tenant, page_id))
        return self._counted(tenant, page) if page else None

    async def create_page(self, tenant, page_id, title, domains, question):
        return await self.page(tenant, self._find_or_make(tenant, page_id, title, tuple(sorted(domains)) if domains else None, question or title))

    async def rename_page(self, tenant, page_id, title):
        page = self.page_rows.get((tenant, page_id))
        if page is None or any(k[0] == tenant and p.id != page_id and p.title.lower() == title.lower() and p.domains == page.domains for k, p in self.page_rows.items()):
            return False
        self.page_rows[tenant, page_id] = replace(page, title=title)
        return True

    async def facts(self, tenant, *, page_id=None, ids=None, source=None, states=None, undecided=False, limit=1000):
        found = []
        for (t, _), f in self.fact_rows.items():
            if t != tenant or (page_id is not None and f.page_id != page_id) or (ids is not None and f.id not in ids) or (source is not None and f.source != source):
                continue
            if (states is not None and f.state not in states) or (undecided and not (f.state == "waiting" or f.gone)):
                continue
            page, doc = self.page_rows[t, f.page_id], self.docs.get((t, f.document_id or ""))
            found.append(replace(f, page_title=page.title, domains=page.domains, document_title=doc.title if doc else None))
        return sorted(found, key=lambda f: f.created_at)[:limit]

    async def add_person_fact(self, tenant, fact_id, page_id, statement, said_by, *, quote, state, relation="new", other_id=None):
        if (tenant, page_id) not in self.page_rows or (tenant, fact_id) in self.fact_rows:
            return False
        self.fact_rows[tenant, fact_id] = Fact(id=fact_id, page_id=page_id, page_title="", statement=statement, state=state, quote=quote, said_by=said_by, relation=relation, other_id=other_id, created_at=self._now())
        if state == "accepted":
            self.decisions.append((tenant, fact_id, "accept", said_by))
        return True

    async def decide(self, tenant, fact_id, decision, *, by, statement, page_id, replaces):
        key = (tenant, fact_id)
        f = self.fact_rows.get(key)
        if f is None:
            return None
        undecided = f.state == "waiting" or (f.state == "accepted" and f.gone)
        decided = f.state == "rejected" or (f.state == "accepted" and not f.gone)
        if not (decided if decision == "reopen" else undecided):
            return None
        if decision == "accept":
            there = self.page_rows.get((tenant, page_id or f.page_id))
            if there is None or there.domains != self.page_rows[tenant, f.page_id].domains:
                return None
            kept = {"said_by": by, "document_id": None, "source": None} if f.gone else {}
            self.fact_rows[key] = replace(f, state="accepted", statement=statement or f.statement, page_id=there.id, gone=False, **kept)
            other = self.fact_rows.get((tenant, f.other_id or ""))
            if replaces and other is not None and other.state in ("accepted", "waiting"):
                self.fact_rows[tenant, other.id] = replace(other, state="replaced", replaced_by=fact_id, gone=False)
        else:
            self.fact_rows[key] = replace(f, state="rejected" if decision == "reject" else "waiting", gone=False, replaced_by=None)
            for k, old in list(self.fact_rows.items()):
                if k[0] == tenant and old.replaced_by == fact_id and old.state == "replaced":
                    said = [d for t, i, d, _ in self.decisions if (t, i) == (tenant, old.id)]
                    self.fact_rows[k] = replace(old, replaced_by=None, state="accepted" if said[-1:] == ["accept"] else "waiting")
        self.decisions.append((tenant, fact_id, decision, by))
        return (await self.facts(tenant, ids=[fact_id]))[0]

    async def publish(self, tenant, page_id, *, title, lines, by, reason, expected):
        page = self.page_rows.get((tenant, page_id))
        if page is None or page.published_version != expected:
            return None
        return self._add_version(tenant, page_id, title, lines, by, reason, published=True)

    async def unpublish(self, tenant, page_id, *, by):
        page = self.page_rows.get((tenant, page_id))
        if page is None or page.published_version is None:
            return False
        self.page_rows[tenant, page_id] = replace(page, published_version=None)
        return True

    def _version(self, tenant: str, page_id: str, number: int | None) -> PageVersion | None:
        return next((v for v in self.version_rows.get((tenant, page_id), []) if v.version == number), None)

    async def version(self, tenant, page_id, version=None):
        page = self.page_rows.get((tenant, page_id))
        return self._version(tenant, page_id, version or page.published_version) if page else None

    async def published(self, tenant):
        found = [self._version(t, p.id, p.published_version) for (t, _), p in self.page_rows.items() if t == tenant and p.published_version]
        return sorted((v for v in found if v is not None), key=lambda v: (v.title.lower(), v.page_id))

    async def versions(self, tenant, page_id, limit):
        return self.version_rows.get((tenant, page_id), [])[::-1][:limit]

    async def set_indexed(self, tenant, page_id, version):
        if (page := self.page_rows.get((tenant, page_id))) is not None:
            self.page_rows[tenant, page_id] = replace(page, indexed_version=version)

    async def pages_to_index(self, limit):
        return [(t, p) for (t, _), p in self.page_rows.items() if p.published_version != p.indexed_version][:limit]

    async def lines(self, tenant: str, page_id: str) -> list[dict[str, Any]]:
        """For a test: what publishing now would give."""
        return page_lines(await self.facts(tenant, page_id=page_id))
