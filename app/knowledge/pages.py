"""Knowledge pages, for the people who keep them and for everyone who reads them (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224).

Postgres decides and search follows: publishing is one transaction, and the page is then written to the documents collection as a document of its own (`source` = `page:<id>`), with its
documents' tags, through the same `ingest_text` as an upload. So answers find it, cite it and are scoped exactly as for any document. A copy that could not be written is written again by the
ingest worker (`repair_index`). Who may call what is the route's to check.
"""
import io
import logging
import uuid
import zipfile
from collections.abc import Sequence
from typing import Any

from app.core import metrics
from app.core.knowledge_pages import (
    PAGE_SOURCE,
    index_text,
    markdown,
    page_lines,
    plain,
)
from app.core.knowledge_text import blocks_of, section_of
from app.core.security import SecurityCtx, author_label
from app.ingestion import ingestor
from app.knowledge import facts_index
from app.ports.outbound.knowledge_pages import (
    Decision,
    Fact,
    KnowledgeDocument,
    Page,
    PageVersion,
    knowledge_store,
)
from app.ports.outbound.retrieval import answer_cache, document_writer

logger = logging.getLogger(__name__)

SYSTEM = "system"
REPAIR_AT_ONCE = 20


async def register(doc: KnowledgeDocument, digest: str) -> None:
    """A document was uploaded: keep this version, take what it no longer says off its pages, and leave the rest to the reading job. Pages are corrected here and not after the reading, so
    a page is wrong for seconds and not until someone reviews."""
    done = await knowledge_store.get().register_document(doc, digest=digest)
    await facts_index.remove(doc.tenant, done.facts_removed)
    if done.pages_changed:
        await repair_index()


async def forget_document(tenant: str, source: str) -> int:
    """A document was deleted: its facts go from every page at once. Returns how many published pages that changed."""
    done = await knowledge_store.get().forget_source(tenant, source)
    await facts_index.remove(tenant, done.facts_removed)
    if done.pages_changed:
        await repair_index()
    return len(done.pages_changed)


async def decide(ctx: SecurityCtx, fact_id: str, decision: Decision, *, statement: str | None = None, page_id: str | None = None, replaces: bool = False) -> Fact | None:
    fact = await knowledge_store.get().decide(ctx["tenant"], fact_id, decision, by=author_label(ctx), statement=statement, page_id=page_id, replaces=replaces)
    if fact is not None:
        metrics.agent_knowledge_decisions_total.labels(decision=decision, edited="yes" if statement else "no").inc()
        logger.info("knowledge_fact_decided", extra={"fact_id": fact_id, "decision": decision})
    return fact


async def state_fact(ctx: SecurityCtx, page_id: str, statement: str) -> bool:
    """A knowledge editor writes a line themselves. It is theirs: the page names them where another line names a document."""
    fact_id = uuid.uuid5(uuid.UUID(page_id), plain(statement)).hex
    added = await knowledge_store.get().add_person_fact(ctx["tenant"], fact_id, page_id, statement, author_label(ctx), quote=None, state="accepted")
    if added:
        await facts_index.put(ctx["tenant"], await knowledge_store.get().facts(ctx["tenant"], ids=[fact_id]))
    return added


async def lines_now(tenant: str, page_id: str) -> list[dict[str, Any]]:
    """The page as publishing would make it, each line under the heading its words stand under in the document. Kept with the version, so a reader never sees a heading nobody published."""
    facts = await knowledge_store.get().facts(tenant, page_id=page_id)
    standing = [f for f in facts if f.state in ("accepted", "replaced") and f.document_id and f.sentence is not None]
    texts = await knowledge_store.get().texts(tenant, sorted({f.document_id for f in standing if f.document_id})) if standing else {}
    # A replaced fact stays with the version it was read from: in a newer one its sentence is another.
    blocks = {document_id: blocks_of(doc.sentences, doc.starts) for document_id, doc in texts.items() if doc.id == document_id}
    sections = {f.id: section for f in standing if (section := section_of(blocks.get(f.document_id or "", []), f.sentence or 0))}
    return page_lines(facts, sections)


async def quotes_on_pages(tenant: str, doc: KnowledgeDocument, pages: Sequence[Page]) -> list[tuple[Fact, Page]]:
    """The facts of this document that one of these pages quotes as it is published, in the document's order."""
    facts = {f.id: f for f in await knowledge_store.get().facts(tenant, source=doc.source, states=("accepted", "repeat")) if f.document_id == doc.id and f.quote and f.sentence is not None}
    found = []
    for page in (p for p in pages if p.published_version and p.id in {f.page_id for f in facts.values()}):
        version = await knowledge_store.get().version(tenant, page.id)
        found += [(facts[s["fact_id"]], page) for line in (version.lines if version else []) for s in line["sources"] if s["fact_id"] in facts]
    return sorted(found, key=lambda at: at[0].sentence or 0)


async def publish(ctx: SecurityCtx, page: Page, *, reason: str = "") -> PageVersion | None:
    """The page as its accepted facts make it now. None when someone published meanwhile, or no fact is accepted."""
    lines = await lines_now(ctx["tenant"], page.id)
    if not lines:
        return None
    version = await knowledge_store.get().publish(ctx["tenant"], page.id, title=page.title, lines=lines, by=author_label(ctx), reason=reason, expected=page.published_version)
    if version is not None:
        metrics.agent_knowledge_pages_published_total.inc()
        await _index(ctx["tenant"], page.id, page.domains, version)
    return version


async def unpublish(ctx: SecurityCtx, page_id: str) -> bool:
    done = await knowledge_store.get().unpublish(ctx["tenant"], page_id, by=author_label(ctx))
    if done:
        await _index(ctx["tenant"], page_id, None, None)
    return done


async def _index(tenant: str, page_id: str, domains: Sequence[str] | None, version: PageVersion | None) -> None:
    """Makes the search copy what is published. Never raises: the page is published (or not) either way, and `repair_index` finds one that is behind."""
    source = f"{PAGE_SOURCE}{page_id}"
    try:
        if version is None:
            await document_writer.get().delete_document(tenant=tenant, source=source)
            await answer_cache.get().knowledge_changed(tenant)  # `ingest_text` says so itself
        else:
            ctx: SecurityCtx = {"tenant": tenant, "principal": SYSTEM, "claims": {}}
            await ingestor.ingest_text(
                index_text(version.title, version.lines), title=version.title, ctx=ctx, source=source, domains=domains, ingest_id=f"{page_id}:{version.version}", queued_at=version.published_at.timestamp()
            )
        await knowledge_store.get().set_indexed(tenant, page_id, version.version if version else None)
    except Exception as exc:  # noqa: BLE001 - the page is published; counted and alerted, and the worker's loop writes it again
        metrics.agent_knowledge_index_failed_total.inc()
        logger.warning("knowledge_page_not_indexed", extra={"page_id": page_id, "error_class": type(exc).__name__})


async def repair_index() -> int:
    """Writes the search copy of every page whose copy is not its published version, of every tenant. Returns how many there were."""
    behind = await knowledge_store.get().pages_to_index(REPAIR_AT_ONCE)
    for tenant, page in behind:
        await _index(tenant, page.id, page.domains, await knowledge_store.get().version(tenant, page.id) if page.published_version else None)
    return len(behind)


def _file_name(title: str, taken: set[str]) -> str:
    base = "-".join(plain(title).split())[:60] or "page"
    name, n = f"{base}.md", 1
    while name in taken:
        n += 1
        name = f"{base}-{n}.md"
    taken.add(name)
    return name


async def export(ctx: SecurityCtx, pages: Sequence[Page]) -> bytes:
    """These pages' published versions as Markdown files in a zip, with an index that links them: nobody is locked in."""
    out, taken, index = io.BytesIO(), {"index.md"}, ["# Knowledge pages", ""]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for page in pages:
            version = await knowledge_store.get().version(ctx["tenant"], page.id) if page.published_version else None
            if version is None:
                continue
            name = _file_name(version.title, taken)
            archive.writestr(name, markdown(version.title, version.lines, version.published_at.date()))
            index.append(f"- [{version.title}]({name})")
        archive.writestr("index.md", "\n".join((*index, "")))
    return out.getvalue()
