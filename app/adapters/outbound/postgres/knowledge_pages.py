"""The `KnowledgeStore` adapter (`app/ports/outbound/knowledge_pages.py`) over the appdata Postgres: the `kp_` tables of postgres-init/54-knowledge-pages.sql.
Statements only, and the tenant is in every one of them but the two the ingest worker's loops ask across tenants (`claim_document`, `pages_to_index`). One `get_connection()` block is one
transaction, which is what makes a decision, or a new version of a document, all or nothing."""
import json
from collections.abc import Sequence
from typing import Any, LiteralString, cast

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.rows import TupleRow

from app.core.knowledge_pages import still_says, without
from app.platform.sql_store import fetch_dict, fetch_dicts, get_connection
from app.ports.outbound.knowledge_pages import (
    Decision,
    Fact,
    FactState,
    KnowledgeDocument,
    NewFact,
    Page,
    PageLink,
    PageVersion,
    Registered,
    Relation,
)

Connection = AsyncConnection[TupleRow]

_FACT: LiteralString = (
    "SELECT f.id, f.page_id, p.title AS page_title, p.domains, f.statement, f.state, f.relation, f.other_id, f.document_id, f.source, d.title AS document_title, f.quote, f.sentence, "
    "f.effective_on, f.said_by, f.replaced_by, f.gone, f.created_at "
    "FROM kp_facts f JOIN kp_pages p ON p.tenant = f.tenant AND p.id = f.page_id LEFT JOIN kp_documents d ON d.tenant = f.tenant AND d.id = f.document_id "
)
# `unpublished_changes`: what the page would say now is not what its published version says. Compared as sets of facts and their words, in SQL, so a list of pages is one statement.
_PAGE: LiteralString = """
SELECT p.id, p.title, p.domains, p.question, p.published_version, p.indexed_version, p.updated_at,
       coalesce(c.accepted, 0) AS accepted, coalesce(c.waiting, 0) AS waiting, coalesce(c.conflicts, 0) AS conflicts, coalesce(c.gone, 0) AS gone, coalesce(c.unsourced, 0) AS unsourced,
       coalesce(c.now_says, '{}') <> coalesce((SELECT array_agg((l ->> 'fact_id') || (l ->> 'statement') ORDER BY (l ->> 'fact_id')) FROM kp_page_versions v,
                jsonb_array_elements(v.lines) l WHERE v.tenant = p.tenant AND v.page_id = p.id AND v.version = p.published_version), '{}')
           OR p.title <> (SELECT v.title FROM kp_page_versions v WHERE v.tenant = p.tenant AND v.page_id = p.id AND v.version = p.published_version) AS changed,
       (SELECT v.title FROM kp_page_versions v WHERE v.tenant = p.tenant AND v.page_id = p.id AND v.version = p.published_version) AS published_title
FROM kp_pages p LEFT JOIN (
    SELECT tenant, page_id, count(*) FILTER (WHERE state = 'accepted' AND NOT gone) AS accepted, count(*) FILTER (WHERE state = 'waiting') AS waiting,
           count(*) FILTER (WHERE state = 'waiting' AND relation IN ('conflicts', 'replaces')) AS conflicts, count(*) FILTER (WHERE state = 'accepted' AND gone) AS gone,
           count(*) FILTER (WHERE state = 'accepted' AND NOT gone AND document_id IS NULL) AS unsourced,
           array_agg(id || statement ORDER BY id) FILTER (WHERE state = 'accepted' AND NOT gone) AS now_says
    FROM kp_facts WHERE tenant = %s GROUP BY tenant, page_id
) c ON c.tenant = p.tenant AND c.page_id = p.id
WHERE p.tenant = %s"""


def audience_of(domains: Sequence[str] | None) -> str:
    return ",".join(sorted(domains or ()))


def _tags(value: Any) -> tuple[str, ...] | None:
    return tuple(sorted(value)) if value else None


def _fact(row: dict[str, Any]) -> Fact:
    return Fact(**{**row, "domains": _tags(row["domains"])})


def _page(row: dict[str, Any]) -> Page:
    changed = row.pop("changed")
    return Page(**{**row, "domains": _tags(row["domains"]), "unpublished_changes": bool(changed)})


def _version(row: dict[str, Any]) -> PageVersion:
    return PageVersion(**row)


async def _withdraw(conn: Connection, tenant: str, fact_ids: Sequence[str], reason: str) -> list[str]:
    """Takes these facts off every published page, as a new version of it (no version at all when nothing is left), and returns those pages. Taking away needs no approval: what it removes
    has lost its source. The ids are random-looking and 32 characters long, so finding one in the stored text finds the fact and nothing else."""
    if not fact_ids:
        return []
    cur = await conn.execute(
        "SELECT p.id, v.title, v.lines FROM kp_pages p JOIN kp_page_versions v ON v.tenant = p.tenant AND v.page_id = p.id AND v.version = p.published_version "
        "WHERE p.tenant = %s AND EXISTS (SELECT 1 FROM unnest(%s::text[]) x WHERE strpos(v.lines::text, x) > 0) ORDER BY p.id FOR UPDATE OF p",
        (tenant, list(fact_ids)),
    )
    pages = await fetch_dicts(cur)
    for page in pages:
        lines = without(page["lines"], set(fact_ids))
        await conn.execute(
            "WITH next AS (UPDATE kp_pages SET last_version = last_version + 1, published_version = CASE WHEN %s THEN last_version + 1 END, updated_at = now() "
            "WHERE tenant = %s AND id = %s RETURNING last_version) "
            "INSERT INTO kp_page_versions (tenant, page_id, version, title, lines, published_by, reason) SELECT %s, %s, last_version, %s, %s, 'system', %s FROM next",
            (bool(lines), tenant, page["id"], tenant, page["id"], page["title"], json.dumps(lines, ensure_ascii=False), reason),
        )
    return [page["id"] for page in pages]


async def _remove_facts(conn: Connection, tenant: str, fact_ids: Sequence[str]) -> None:
    """Facts that may not stay, with every trace of their words: page versions that quoted one (`_withdraw` has replaced a published one), the decisions on them. What only repeated one
    waits for a decision of its own."""
    ids = list(fact_ids)
    if not ids:
        return
    await conn.execute(
        "UPDATE kp_facts SET state = CASE WHEN state = 'repeat' THEN 'waiting' ELSE state END, relation = 'new', other_id = NULL WHERE tenant = %s AND other_id = ANY(%s)", (tenant, ids)
    )
    # What a removed fact had replaced does not come back by itself: it was out of date, and only a person can say it is true again.
    await conn.execute("UPDATE kp_facts SET state = 'rejected', replaced_by = NULL WHERE tenant = %s AND replaced_by = ANY(%s) AND state = 'replaced'", (tenant, ids))
    await conn.execute("DELETE FROM kp_page_versions v WHERE v.tenant = %s AND EXISTS (SELECT 1 FROM unnest(%s::text[]) x WHERE strpos(v.lines::text, x) > 0)", (tenant, ids))
    await conn.execute("DELETE FROM kp_decisions WHERE tenant = %s AND fact_id = ANY(%s)", (tenant, ids))
    await conn.execute("DELETE FROM kp_facts WHERE tenant = %s AND id = ANY(%s)", (tenant, ids))


async def _drop_empty_pages(conn: Connection, tenant: str) -> None:
    """A page nobody published or asked for, with no fact left, was only the reading's idea of a topic."""
    await conn.execute(
        "DELETE FROM kp_pages p WHERE p.tenant = %s AND p.published_version IS NULL AND p.indexed_version IS NULL AND p.question IS NULL AND p.last_version = 0 "
        "AND NOT EXISTS (SELECT 1 FROM kp_facts f WHERE f.tenant = p.tenant AND f.page_id = p.id)",
        (tenant,),
    )


async def _find_or_make_page(conn: Connection, tenant: str, page_id: str, title: str, domains: Sequence[str] | None, question: str | None = None) -> str:
    cur = await conn.execute(
        "INSERT INTO kp_pages (tenant, id, title, domains, audience, question) VALUES (%s, %s, %s, %s, %s, %s) "
        # DO UPDATE and not DO NOTHING: only a changed row is returned, and two documents read at once may both name this page.
        "ON CONFLICT (tenant, audience, lower(title)) DO UPDATE SET question = coalesce(kp_pages.question, excluded.question) RETURNING id",
        (tenant, page_id, title, list(domains) if domains else None, audience_of(domains), question),
    )
    row = await cur.fetchone()
    if row is None:
        raise RuntimeError("an upsert that always writes returned no row")
    return str(row[0])


class PgKnowledgeStore:
    async def register_document(self, doc: KnowledgeDocument, *, digest: str) -> Registered:
        async with get_connection() as conn:
            # Two uploads of one name can finish in either order. The lock makes the second see the first, and the one queued later wins.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"kp:{doc.tenant}:{doc.source}",))
            cur = await conn.execute(
                "SELECT id, digest, domains, queued_at FROM kp_documents WHERE tenant = %s AND source = %s AND superseded_by IS NULL", (doc.tenant, doc.source)
            )
            old = await fetch_dict(cur)
            if old is not None:
                same_audience = audience_of(old["domains"]) == audience_of(doc.domains)
                if old["id"] == doc.id or (doc.queued_at is not None and old["queued_at"] > doc.queued_at) or (old["digest"] == digest and same_audience):
                    return Registered(read_it=False)
                await conn.execute("UPDATE kp_documents SET superseded_by = %s, sentences = '{}', starts = '{}' WHERE tenant = %s AND id = %s", (doc.id, doc.tenant, old["id"]))
            await conn.execute(
                "INSERT INTO kp_documents (tenant, id, source, title, domains, digest, sentences, starts, uploaded_by, queued_at, replaces, unread) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s, now()), %s, %s)",
                (doc.tenant, doc.id, doc.source, doc.title, list(doc.domains) if doc.domains else None, digest, doc.sentences, doc.starts, doc.uploaded_by, doc.queued_at,
                 old["id"] if old else None, doc.unread),
            )
            return Registered(read_it=True) if old is None else await self._carry_over(conn, doc, same_audience=same_audience)

    async def _carry_over(self, conn: Connection, doc: KnowledgeDocument, *, same_audience: bool) -> Registered:
        cur = await conn.execute("SELECT id, quote, state FROM kp_facts WHERE tenant = %s AND source = %s", (doc.tenant, doc.source))
        moved, gone, removed = [], [], []
        for fact in await fetch_dicts(cur):
            at = still_says(fact["quote"], doc.sentences) if same_audience else None
            if at is not None:
                moved.append((at, fact["id"]))
            elif not same_audience or fact["state"] in ("waiting", "repeat"):
                removed.append(fact["id"])
            elif fact["state"] == "accepted":
                gone.append(fact["id"])
            # A rejected or replaced fact stays with the old version: it says what was decided about words that are no longer there.
        for at, fact_id in moved:
            await conn.execute("UPDATE kp_facts SET document_id = %s, sentence = %s, gone = FALSE WHERE tenant = %s AND id = %s", (doc.id, at, doc.tenant, fact_id))
        await conn.execute("UPDATE kp_facts SET gone = TRUE WHERE tenant = %s AND id = ANY(%s)", (doc.tenant, gone))
        pages = await _withdraw(conn, doc.tenant, [*gone, *removed], "A new version of a document no longer says it")
        await _remove_facts(conn, doc.tenant, removed)
        return Registered(read_it=True, pages_changed=pages, facts_removed=removed)

    async def claim_document(self, *, lease_seconds: int, max_attempts: int) -> KnowledgeDocument | None:
        async with get_connection() as conn:
            # One claim at a time, so that two readers cannot each miss the other's: a tenant's documents are read one after another, or two that contradict each other, read at the same
            # moment, would both look new.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('kp:claim', 0))")
            await conn.execute(
                "UPDATE kp_documents SET status = 'failed', error = coalesce(error, 'its reader stopped'), lease_until = NULL WHERE status = 'reading' AND lease_until < now() AND attempts >= %s",
                (max_attempts,),
            )
            cur = await conn.execute(
                "UPDATE kp_documents SET status = 'reading', attempts = attempts + 1, lease_until = now() + make_interval(secs => %s) WHERE (tenant, id) = ("
                "SELECT tenant, id FROM kp_documents d WHERE superseded_by IS NULL AND (status = 'waiting' AND (lease_until IS NULL OR lease_until < now()) "
                "OR status = 'reading' AND lease_until < now()) AND NOT EXISTS (SELECT 1 FROM kp_documents r WHERE r.tenant = d.tenant AND r.status = 'reading' AND r.superseded_by IS NULL AND r.lease_until >= now()) ORDER BY queued_at LIMIT 1 FOR UPDATE SKIP LOCKED) "
                "RETURNING id, tenant, source, title, domains, sentences, uploaded_by, status, attempts, queued_at, replaces, unread",
                (lease_seconds,),
            )
            row = await fetch_dict(cur)
            return KnowledgeDocument(**{**row, "domains": _tags(row["domains"])}) if row else None

    async def finish_document(self, doc: KnowledgeDocument, facts: Sequence[NewFact], *, dropped: int) -> list[Fact]:
        async with get_connection() as conn:
            # `attempts` is the claim: a reader whose lease ran out and was taken over finds another number and stores nothing.
            cur = await conn.execute(
                "UPDATE kp_documents SET status = 'read', read_at = now(), lease_until = NULL, dropped = %s, error = NULL "
                "WHERE tenant = %s AND id = %s AND status = 'reading' AND attempts = %s AND superseded_by IS NULL",
                (dropped, doc.tenant, doc.id, doc.attempts),
            )
            if cur.rowcount != 1:
                return []
            for fact in facts:
                page_id = await self._page_for(conn, doc, fact)
                cur = await conn.execute(
                    "SELECT 1 FROM kp_facts WHERE tenant = %s AND id = %s AND state IN ('waiting', 'accepted') FOR SHARE", (doc.tenant, fact.other_id)
                )
                known = await cur.fetchone() is not None  # rejected or removed while the document was read: then this fact stands alone
                relation = fact.relation if known else "new"
                await conn.execute(
                    "INSERT INTO kp_facts (tenant, id, page_id, document_id, source, statement, quote, sentence, effective_on, state, relation, other_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (tenant, id) DO NOTHING",
                    (doc.tenant, fact.id, page_id, doc.id, doc.source, fact.statement, fact.quote, fact.sentence, fact.effective_on, "repeat" if relation == "same" else "waiting",
                     relation, fact.other_id if known else None),
                )
            await _drop_empty_pages(conn, doc.tenant)
            cur = await conn.execute(f"{_FACT} WHERE f.tenant = %s AND f.id = ANY(%s)", (doc.tenant, [f.id for f in facts]))
            return [_fact(row) for row in await fetch_dicts(cur)]

    @staticmethod
    async def _page_for(conn: Connection, doc: KnowledgeDocument, fact: NewFact) -> str:
        if fact.page_id is not None:
            cur = await conn.execute(
                "SELECT id FROM kp_pages WHERE tenant = %s AND id = %s AND audience = %s FOR SHARE", (doc.tenant, fact.page_id, audience_of(doc.domains))
            )
            if (row := await cur.fetchone()) is not None:
                return str(row[0])
        return await _find_or_make_page(conn, doc.tenant, fact.id, fact.page_title, doc.domains)

    async def release_document(self, doc: KnowledgeDocument, *, error: str, failed: bool) -> None:
        async with get_connection() as conn:
            await conn.execute(
                # `lease_until` on a waiting row is when it may be tried again: a minute per attempt.
                "UPDATE kp_documents SET status = %s, error = %s, lease_until = CASE WHEN %s THEN NULL ELSE now() + make_interval(mins => attempts) END "
                "WHERE tenant = %s AND id = %s AND status = 'reading' AND attempts = %s",
                ("failed" if failed else "waiting", error, failed, doc.tenant, doc.id, doc.attempts),
            )

    async def forget_source(self, tenant: str, source: str) -> Registered:
        async with get_connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"kp:{tenant}:{source}",))
            cur = await conn.execute("SELECT id FROM kp_facts WHERE tenant = %s AND source = %s", (tenant, source))
            ids = [row[0] for row in await cur.fetchall()]
            pages = await _withdraw(conn, tenant, ids, "A document was deleted")
            await _remove_facts(conn, tenant, ids)
            await conn.execute("DELETE FROM kp_documents WHERE tenant = %s AND source = %s", (tenant, source))
            await _drop_empty_pages(conn, tenant)
            return Registered(read_it=False, pages_changed=pages, facts_removed=ids)

    async def documents(self, tenant: str, limit: int, *, document_id: str | None = None) -> list[KnowledgeDocument]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT d.id, d.tenant, d.source, d.title, d.domains, d.uploaded_by, d.status, d.attempts, d.queued_at, d.read_at, d.replaces, d.dropped, d.unread, d.error, "
                "(SELECT count(*) FROM kp_facts f WHERE f.tenant = d.tenant AND f.document_id = d.id) AS facts "
                "FROM kp_documents d WHERE d.tenant = %s AND d.superseded_by IS NULL AND (%s::text IS NULL OR d.id = %s) ORDER BY d.queued_at DESC LIMIT %s",
                (tenant, document_id, document_id, limit),
            )
            return [KnowledgeDocument(**{**row, "domains": _tags(row["domains"]), "sentences": []}) for row in await fetch_dicts(cur)]

    async def texts(self, tenant: str, document_ids: Sequence[str]) -> dict[str, KnowledgeDocument]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT asked.id AS asked, d.id, d.tenant, d.source, d.title, d.domains, d.sentences, d.starts, d.uploaded_by, d.status, d.queued_at, d.unread "
                "FROM kp_documents asked JOIN kp_documents d ON d.tenant = asked.tenant AND d.source = asked.source AND d.superseded_by IS NULL "
                "WHERE asked.tenant = %s AND asked.id = ANY(%s)",
                (tenant, list(document_ids)),
            )
            return {row.pop("asked"): KnowledgeDocument(**{**row, "domains": _tags(row["domains"])}) for row in await fetch_dicts(cur)}

    async def pages(self, tenant: str) -> list[Page]:
        async with get_connection() as conn:
            cur = await conn.execute(f"{_PAGE} ORDER BY lower(p.title)", (tenant, tenant))
            return [_page(row) for row in await fetch_dicts(cur)]

    async def links(self, tenant: str) -> list[PageLink]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "WITH said AS (SELECT DISTINCT page_id, source FROM kp_facts WHERE tenant = %s AND source IS NOT NULL AND NOT gone AND state IN ('waiting', 'accepted', 'repeat')), "
                "shared AS (SELECT a.page_id AS a, b.page_id AS b, array_agg(DISTINCT d.title ORDER BY d.title) AS documents FROM said a JOIN said b ON b.source = a.source AND a.page_id < b.page_id "
                "JOIN kp_documents d ON d.tenant = %s AND d.source = a.source AND d.superseded_by IS NULL GROUP BY 1, 2), "
                "apart AS (SELECT least(f.page_id, o.page_id) AS a, greatest(f.page_id, o.page_id) AS b, count(*) AS conflicts FROM kp_facts f JOIN kp_facts o ON o.tenant = f.tenant AND o.id = f.other_id "
                "WHERE f.tenant = %s AND f.state = 'waiting' AND f.relation IN ('replaces', 'conflicts') AND f.page_id <> o.page_id GROUP BY 1, 2) "
                "SELECT a, b, coalesce(documents, '{}') AS documents, coalesce(conflicts, 0) AS conflicts FROM shared FULL JOIN apart USING (a, b) ORDER BY a, b",
                (tenant, tenant, tenant),
            )
            return [PageLink(row["a"], row["b"], tuple(row["documents"]), row["conflicts"]) for row in await fetch_dicts(cur)]

    async def page(self, tenant: str, page_id: str) -> Page | None:
        async with get_connection() as conn:
            cur = await conn.execute(f"{_PAGE} AND p.id = %s", (tenant, tenant, page_id))
            row = await fetch_dict(cur)
            return _page(row) if row else None

    async def create_page(self, tenant: str, page_id: str, title: str, domains: Sequence[str] | None, question: str | None) -> Page:
        async with get_connection() as conn:
            found = await _find_or_make_page(conn, tenant, page_id, title, domains, question or title)
        page = await self.page(tenant, found)
        if page is None:
            raise RuntimeError("the page just made is gone")
        return page

    async def rename_page(self, tenant: str, page_id: str, title: str) -> bool:
        try:
            async with get_connection() as conn:
                cur = await conn.execute("UPDATE kp_pages SET title = %s, updated_at = now() WHERE tenant = %s AND id = %s", (title, tenant, page_id))
                return cur.rowcount == 1
        except UniqueViolation:
            return False

    async def facts(
        self, tenant: str, *, page_id: str | None = None, ids: Sequence[str] | None = None, source: str | None = None, states: Sequence[FactState] | None = None,
        undecided: bool = False, limit: int = 1000,
    ) -> list[Fact]:
        where: LiteralString = " WHERE f.tenant = %s"
        values: list[Any] = [tenant]
        if page_id is not None:
            where, values = where + " AND f.page_id = %s", [*values, page_id]
        if ids is not None:
            where, values = where + " AND f.id = ANY(%s)", [*values, list(ids)]
        if source is not None:
            where, values = where + " AND f.source = %s", [*values, source]
        if states is not None:
            where, values = where + " AND f.state = ANY(%s)", [*values, list(states)]
        if undecided:
            where += " AND (f.state = 'waiting' OR f.state = 'accepted' AND f.gone)"
        async with get_connection() as conn:
            cur = await conn.execute(f"{_FACT}{where} ORDER BY f.created_at, f.source, f.sentence, f.id LIMIT %s", (*values, limit))
            return [_fact(row) for row in await fetch_dicts(cur)]

    async def add_person_fact(self, tenant: str, fact_id: str, page_id: str, statement: str, said_by: str, *, quote: str | None, state: FactState, relation: Relation = "new", other_id: str | None = None) -> bool:
        async with get_connection() as conn:
            cur = await conn.execute(
                "INSERT INTO kp_facts (tenant, id, page_id, statement, said_by, quote, state, relation, other_id) SELECT %s, %s, p.id, %s, %s, %s, %s, %s, %s FROM kp_pages p WHERE p.tenant = %s AND p.id = %s "
                "ON CONFLICT (tenant, id) DO NOTHING",
                (tenant, fact_id, statement, said_by, quote, state, relation, other_id, tenant, page_id),
            )
            if cur.rowcount == 1 and state == "accepted":
                await conn.execute("INSERT INTO kp_decisions (tenant, fact_id, decision, decided_by) VALUES (%s, %s, 'accept', %s)", (tenant, fact_id, said_by))
            return cur.rowcount == 1

    async def decide(self, tenant: str, fact_id: str, decision: Decision, *, by: str, statement: str | None, page_id: str | None, replaces: bool) -> Fact | None:
        async with get_connection() as conn:
            cur = await conn.execute(f"{_FACT} WHERE f.tenant = %s AND f.id = %s FOR UPDATE OF f", (tenant, fact_id))
            row = await fetch_dict(cur)
            if row is None:
                return None
            fact = _fact(row)
            undecided = fact.state == "waiting" or (fact.state == "accepted" and fact.gone)
            decided = fact.state == "rejected" or (fact.state == "accepted" and not fact.gone)
            if not (decided if decision == "reopen" else undecided):
                return None
            if decision == "accept":
                if page_id is not None and not await self._may_move(conn, tenant, fact.page_id, page_id):
                    return None
                # Kept although its document dropped it: then it is this person's word, and the page says so.
                await conn.execute(
                    "UPDATE kp_facts SET state = 'accepted', statement = coalesce(%s, statement), page_id = coalesce(%s, page_id), said_by = CASE WHEN gone THEN %s ELSE said_by END, "
                    "document_id = CASE WHEN gone THEN NULL ELSE document_id END, source = CASE WHEN gone THEN NULL ELSE source END, gone = FALSE WHERE tenant = %s AND id = %s",
                    (statement, page_id, by, tenant, fact_id),
                )
                if replaces and fact.other_id is not None:
                    await conn.execute(
                        "UPDATE kp_facts SET state = 'replaced', replaced_by = %s, gone = FALSE WHERE tenant = %s AND id = %s AND state IN ('accepted', 'waiting')", (fact_id, tenant, fact.other_id)
                    )
            else:
                await conn.execute(
                    "UPDATE kp_facts SET state = %s, gone = FALSE, replaced_by = NULL WHERE tenant = %s AND id = %s", ("rejected" if decision == "reject" else "waiting", tenant, fact_id)
                )
                # Taking a decision back also takes back what it replaced: to accepted only if a person had accepted it, else to the list it was on.
                await conn.execute(
                    "UPDATE kp_facts f SET replaced_by = NULL, state = CASE WHEN "
                    "(SELECT d.decision FROM kp_decisions d WHERE d.tenant = f.tenant AND d.fact_id = f.id ORDER BY d.id DESC LIMIT 1) = 'accept' THEN 'accepted' ELSE 'waiting' END "
                    "WHERE f.tenant = %s AND f.replaced_by = %s AND f.state = 'replaced'",
                    (tenant, fact_id),
                )
            await conn.execute("INSERT INTO kp_decisions (tenant, fact_id, decision, decided_by) VALUES (%s, %s, %s, %s)", (tenant, fact_id, decision, by))
            await conn.execute("UPDATE kp_pages SET updated_at = now() WHERE tenant = %s AND id = ANY(%s)", (tenant, [fact.page_id, page_id or fact.page_id]))
            cur = await conn.execute(f"{_FACT} WHERE f.tenant = %s AND f.id = %s", (tenant, fact_id))
            changed = await fetch_dict(cur)
            return _fact(changed) if changed else None

    @staticmethod
    async def _may_move(conn: Connection, tenant: str, here: str, there: str) -> bool:
        cur = await conn.execute("SELECT count(DISTINCT audience) = 1 AND bool_or(id = %s) FROM kp_pages WHERE tenant = %s AND id = ANY(%s)", (there, tenant, [here, there]))
        row = await cur.fetchone()
        return bool(row and row[0])

    async def publish(
        self, tenant: str, page_id: str, *, title: str, lines: Sequence[dict[str, Any]], by: str, reason: str, expected: int | None
    ) -> PageVersion | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE kp_pages SET last_version = last_version + 1, published_version = last_version + 1, updated_at = now() "
                "WHERE tenant = %s AND id = %s AND published_version IS NOT DISTINCT FROM %s RETURNING last_version",
                (tenant, page_id, expected),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            cur = await conn.execute(
                "INSERT INTO kp_page_versions (tenant, page_id, version, title, lines, published_by, reason) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                "RETURNING page_id, version, title, lines, published_by, published_at, reason",
                (tenant, page_id, row[0], title, json.dumps(list(lines), ensure_ascii=False), by, reason),
            )
            made = await fetch_dict(cur)
            return _version(cast(dict[str, Any], made))

    async def unpublish(self, tenant: str, page_id: str, *, by: str) -> bool:
        async with get_connection() as conn:
            cur = await conn.execute(
                "UPDATE kp_pages SET published_version = NULL, updated_at = now() WHERE tenant = %s AND id = %s AND published_version IS NOT NULL", (tenant, page_id)
            )
            return cur.rowcount == 1

    async def version(self, tenant: str, page_id: str, version: int | None = None) -> PageVersion | None:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT v.page_id, v.version, v.title, v.lines, v.published_by, v.published_at, v.reason FROM kp_page_versions v JOIN kp_pages p ON p.tenant = v.tenant AND p.id = v.page_id "
                "WHERE v.tenant = %s AND v.page_id = %s AND v.version = coalesce(%s, p.published_version)",
                (tenant, page_id, version),
            )
            row = await fetch_dict(cur)
            return _version(row) if row else None

    async def published(self, tenant: str) -> list[PageVersion]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT v.page_id, v.version, v.title, v.lines, v.published_by, v.published_at, v.reason FROM kp_pages p "
                "JOIN kp_page_versions v ON v.tenant = p.tenant AND v.page_id = p.id AND v.version = p.published_version WHERE p.tenant = %s ORDER BY lower(v.title), v.page_id",
                (tenant,),
            )
            return [_version(row) for row in await fetch_dicts(cur)]

    async def versions(self, tenant: str, page_id: str, limit: int) -> list[PageVersion]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT page_id, version, title, lines, published_by, published_at, reason FROM kp_page_versions WHERE tenant = %s AND page_id = %s ORDER BY version DESC LIMIT %s",
                (tenant, page_id, limit),
            )
            return [_version(row) for row in await fetch_dicts(cur)]

    async def set_indexed(self, tenant: str, page_id: str, version: int | None) -> None:
        async with get_connection() as conn:
            await conn.execute("UPDATE kp_pages SET indexed_version = %s WHERE tenant = %s AND id = %s", (version, tenant, page_id))

    async def pages_to_index(self, limit: int) -> list[tuple[str, Page]]:
        async with get_connection() as conn:
            cur = await conn.execute(
                "SELECT tenant, id, title, domains, published_version, indexed_version FROM kp_pages WHERE published_version IS DISTINCT FROM indexed_version ORDER BY updated_at LIMIT %s", (limit,)
            )
            return [
                (row["tenant"], Page(id=row["id"], title=row["title"], domains=_tags(row["domains"]), published_version=row["published_version"], indexed_version=row["indexed_version"]))
                for row in await fetch_dicts(cur)
            ]
