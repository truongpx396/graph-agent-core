"""`/v1/knowledge/...`: knowledge pages (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224).

Two kinds of caller. Anyone may read a PUBLISHED page of an assistant they may open: they are answered from it already. A knowledge editor (`KNOWLEDGE_EDITOR_ROLES`) who may open one also
sees its drafts, decides on facts and publishes. A page a person may not see is answered as one that does not exist, and a request that names a fact or a page is checked against the page's
own audience here, before anything is changed.
"""
import logging
import uuid
from collections.abc import Sequence
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.adapters.inbound.api.deps import get_ctx, get_domain, openable_domains
from app.adapters.inbound.api.schemas import (
    KnowledgeBlock,
    KnowledgeDecision,
    KnowledgeDocumentChanges,
    KnowledgeDocumentList,
    KnowledgeDocumentStatus,
    KnowledgeDocumentText,
    KnowledgeDraft,
    KnowledgeDraftKeep,
    KnowledgeDraftList,
    KnowledgeDraftRequest,
    KnowledgeDraftsKept,
    KnowledgeFact,
    KnowledgeHit,
    KnowledgeHitLine,
    KnowledgeLine,
    KnowledgeLink,
    KnowledgeMap,
    KnowledgeMention,
    KnowledgePage,
    KnowledgePageChanges,
    KnowledgePageDetail,
    KnowledgePageList,
    KnowledgePagePublish,
    KnowledgePageRename,
    KnowledgePageStart,
    KnowledgeQuote,
    KnowledgeRelated,
    KnowledgeRelatedList,
    KnowledgeReview,
    KnowledgeSearch,
    KnowledgeStatement,
    KnowledgeVersion,
)
from app.agent.runtime import sessions
from app.agent.runtime.stream import get_pending_approval
from app.core.config import settings
from app.core.knowledge_access import KNOWLEDGE_EDITOR_ONLY, may_edit_knowledge
from app.core.knowledge_links import Titles, looked_for, mentions
from app.core.knowledge_pages import (
    clean_statement,
    clean_title,
    is_read,
    may_see,
)
from app.core.knowledge_text import blocks_of, quote_ends
from app.core.scrubbing import scrub
from app.core.security import SecurityCtx
from app.core.session_access import Action, split_names
from app.domains.registry import DOMAINS
from app.knowledge import drafts as knowledge_drafts
from app.knowledge import pages as knowledge
from app.knowledge.reading import ReadingStoppedError
from app.ports.outbound.jobs import turn_queue
from app.ports.outbound.knowledge_pages import (
    Fact,
    KnowledgeDocument,
    Page,
    knowledge_store,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/knowledge", tags=["knowledge"])

REVIEW_LIMIT = 300
REVIEW_READ = 2_000  # before what the caller may not see is taken out
DOCUMENT_LIMIT = 200
VERSION_LIMIT = 20
RELATED_LIMIT = 12
HIT_LIMIT = 20
HIT_LINES = 3
_EDITOR: dict[int | str, dict[str, Any]] = {403: {"description": "Not a knowledge editor."}}
_PAGE: dict[int | str, dict[str, Any]] = {404: {"description": "No such page for this caller."}}
_NO_PAGE = "no such page"
_NO_DOCUMENT = "no such document"
_NOT_A_STATEMENT = "A page cannot say that: one plain sentence, with no credential, account number or instruction to the assistant."


def _sees(ctx: SecurityCtx, domains: Sequence[str] | None) -> bool:
    openable = openable_domains(ctx)
    return may_see(domains, openable, [d for d in openable if DOMAINS[d][0].audience == "staff"])


def _editor(ctx: SecurityCtx) -> SecurityCtx:
    if not may_edit_knowledge(ctx, settings):
        raise HTTPException(403, KNOWLEDGE_EDITOR_ONLY)
    return ctx


async def _page_for(ctx: SecurityCtx, page_id: str, *, published_only: bool = False) -> Page:
    page = await knowledge_store.get().page(ctx["tenant"], page_id)
    if page is None or not _sees(ctx, page.domains) or (published_only and page.published_version is None):
        raise HTTPException(404, _NO_PAGE)
    return page


def _page_out(page: Page) -> KnowledgePage:
    return KnowledgePage.model_validate({**asdict(page), "domains": list(page.domains) if page.domains else None})


def _title(page: Page, *, can_edit: bool) -> str:
    """A page's title for this caller: a reader keeps the published one while an editor's new title waits."""
    return page.title if can_edit else page.published_title or page.title


def _published_out(page: Page) -> KnowledgePage:
    """A page as somebody who does not edit sees it: that there is a draft, a conflict or a doubt about it is the editors' business."""
    return KnowledgePage(id=page.id, title=_title(page, can_edit=False), domains=list(page.domains) if page.domains else None, published_version=page.published_version, accepted=page.accepted)


def _opens_documents(ctx: SecurityCtx) -> bool:
    """Whether this caller may read a whole document that answers them. A customer may not: what they get is the pages and the answers."""
    return may_edit_knowledge(ctx, settings) or _sees(ctx, None)


async def _readable(ctx: SecurityCtx) -> dict[str, str]:
    """The id and title of every page this caller may open: a link to any other would say that it exists."""
    can_edit = may_edit_knowledge(ctx, settings)
    return {p.id: _title(p, can_edit=can_edit) for p in await knowledge_store.get().pages(ctx["tenant"]) if _sees(ctx, p.domains) and (can_edit or p.published_version)}


def _lines_out(ctx: SecurityCtx, lines: Sequence[dict[str, Any]], titles: dict[str, str]) -> list[KnowledgeLine]:
    named = mentions(lines, titles)
    out = [KnowledgeLine.model_validate({**line, "mentions": [KnowledgeMention(page_id=p, words=w) for p, w in named[line["fact_id"]]]}) for line in lines]
    if not _opens_documents(ctx):
        for source in (s for line in out for s in line.sources):
            source.document_id = None
    return out


def _fact_out(fact: Fact, others: dict[str, Fact]) -> KnowledgeFact:
    other = others.get(fact.other_id or "")
    return KnowledgeFact.model_validate({**asdict(fact), "other": _fact_out(other, {}) if other else None})


async def _with_others(ctx: SecurityCtx, facts: Sequence[Fact]) -> list[KnowledgeFact]:
    """Each fact beside the known one it is about, when the caller may see that one's page too."""
    ids = [f.other_id for f in facts if f.other_id]
    others = {f.id: f for f in await knowledge_store.get().facts(ctx["tenant"], ids=ids) if _sees(ctx, f.domains)} if ids else {}
    return [_fact_out(f, others) for f in facts]


@router.get("/pages", response_model=KnowledgePageList)
async def list_knowledge_pages(ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePageList:
    """The pages this caller may read, by title: every one for a knowledge editor, the published ones for anyone else."""
    can_edit = may_edit_knowledge(ctx, settings)
    pages = [p for p in await knowledge_store.get().pages(ctx["tenant"]) if _sees(ctx, p.domains)]
    return KnowledgePageList(can_edit=can_edit, reads_documents=bool(split_names(settings.knowledge_page_domains)), pages=[_page_out(p) for p in pages] if can_edit else [_published_out(p) for p in pages if p.published_version])


@router.post("/pages", response_model=KnowledgePage, responses={**_EDITOR, 422: {"description": "The title cannot be used, or a domain does not exist for this caller."}})
async def start_knowledge_page(body: KnowledgePageStart, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePage:
    """Starts a page, or answers with the one that has this title for the same readers. It is empty until somebody states a fact on it or a document is read that fits its title."""
    _editor(ctx)
    title = clean_title(body.title)
    question = clean_statement(body.question) if body.question else None
    openable = openable_domains(ctx)
    if not title or question == "" or not all(d in openable for d in body.domains or ()) or not _sees(ctx, body.domains):
        raise HTTPException(422, "Use a short plain title, a plain question, and assistants you may open.")
    return _page_out(await knowledge_store.get().create_page(ctx["tenant"], uuid.uuid4().hex, title, sorted(set(body.domains)) if body.domains else None, question))


@router.get("/pages/{page_id}", response_model=KnowledgePageDetail, responses=_PAGE)
async def read_knowledge_page(page_id: str, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePageDetail:
    """A page as it is published, each line with its document's own words. A knowledge editor also gets its draft, what waits for a decision on it and its latest versions."""
    can_edit = may_edit_knowledge(ctx, settings)
    page = await _page_for(ctx, page_id, published_only=not can_edit)
    store, tenant = knowledge_store.get(), ctx["tenant"]
    published = await store.version(tenant, page.id)
    titles = {i: title for i, title in (await _readable(ctx)).items() if i != page.id}
    detail = KnowledgePageDetail(
        can_edit=can_edit, page=_page_out(page) if can_edit else _published_out(page), lines=_lines_out(ctx, published.lines, titles) if published else [],
        published_at=published.published_at if published else None, published_by=published.published_by if published else None,
    )
    if can_edit:
        detail.draft = _lines_out(ctx, await knowledge.lines_now(tenant, page.id), titles)
        detail.facts = await _with_others(ctx, await store.facts(tenant, page_id=page.id, undecided=True))
        detail.versions = [KnowledgeVersion(version=v.version, published_by=v.published_by, published_at=v.published_at, reason=v.reason) for v in await store.versions(tenant, page.id, VERSION_LIMIT)]
    return detail


@router.get("/pages/{page_id}/related", response_model=KnowledgeRelatedList, responses=_PAGE)
async def read_related_pages(page_id: str, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeRelatedList:
    """The pages that lead to this one: their lines have its title, or a document says something on both. Only pages this caller may read."""
    can_edit = may_edit_knowledge(ctx, settings)
    page = await _page_for(ctx, page_id, published_only=not can_edit)
    store, tenant = knowledge_store.get(), ctx["tenant"]
    titles = {i: title for i, title in (await _readable(ctx)).items() if i != page.id}
    finder = Titles({page.id: _title(page, can_edit=can_edit)})
    found = {v.page_id: KnowledgeRelated(page_id=v.page_id, title=titles[v.page_id], names_this=True) for v in await store.published(tenant)
             if v.page_id in titles and any(finder.found_in(line["statement"]) for line in v.lines)}
    for link in await store.links(tenant):
        other = link.b if link.a == page.id else link.a
        if page.id in (link.a, link.b) and other in titles and (can_edit or link.documents):
            related = found.setdefault(other, KnowledgeRelated(page_id=other, title=titles[other]))
            related.documents, related.conflicts = list(link.documents), link.conflicts if can_edit else 0
    return KnowledgeRelatedList(pages=sorted(found.values(), key=lambda r: (not r.names_this, -r.conflicts, -len(r.documents), r.title.lower()))[:RELATED_LIMIT])


@router.get("/search", response_model=KnowledgeSearch)
async def search_knowledge_pages(q: Annotated[str, Query(min_length=2, max_length=100, description="Words, in any order; the start of each is enough.")], ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeSearch:
    """The lines of published pages that have these words, without case and accents. Words as written, not by meaning: that is what an assistant's search does."""
    readable = await _readable(ctx)
    hits = looked_for(q, [(v.page_id, v.title, v.lines) for v in await knowledge_store.get().published(ctx["tenant"]) if v.page_id in readable])
    return KnowledgeSearch(hits=[
        KnowledgeHit(page_id=h.page_id, title=h.title, lines=[KnowledgeHitLine(fact_id=line["fact_id"], statement=line["statement"]) for line in h.lines[:HIT_LINES]], more=max(0, len(h.lines) - HIT_LINES))
        for h in hits[:HIT_LIMIT]
    ])


@router.patch("/pages/{page_id}", response_model=KnowledgePage, responses={**_EDITOR, **_PAGE, 409: {"description": "Another page for the same readers has this title."}})
async def rename_knowledge_page(page_id: str, body: KnowledgePageRename, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePage:
    """Gives a page another title. Readers see it once the page is published again."""
    _editor(ctx)
    await _page_for(ctx, page_id)
    title = clean_title(body.title)
    if not title:
        raise HTTPException(422, "Use a short plain title.")
    if not await knowledge_store.get().rename_page(ctx["tenant"], page_id, title):
        raise HTTPException(409, "Another page has this title.")
    return _page_out(await _page_for(ctx, page_id))


@router.post("/pages/{page_id}/publish", response_model=KnowledgePage, responses={**_EDITOR, **_PAGE, 409: {"description": "Published by somebody else meanwhile, or nothing on it is accepted."}})
async def publish_knowledge_page(page_id: str, body: KnowledgePagePublish, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePage:
    """Publishes the page as its accepted facts make it now. The assistants of its domains are answered from it from then on."""
    _editor(ctx)
    page = await _page_for(ctx, page_id)
    if page.published_version != body.expected_version:
        raise HTTPException(409, "The page was published meanwhile. Read it again.")
    if await knowledge.publish(ctx, page) is None:
        raise HTTPException(409, "Nothing to publish: accept a fact first, or read the page again.")
    return _page_out(await _page_for(ctx, page_id))


@router.post("/pages/{page_id}/unpublish", response_model=KnowledgePage, responses={**_EDITOR, **_PAGE})
async def unpublish_knowledge_page(page_id: str, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePage:
    """Takes a page away from the assistants and the readers. Its facts and its versions stay, so it can be published again."""
    _editor(ctx)
    await _page_for(ctx, page_id)
    await knowledge.unpublish(ctx, page_id)
    return _page_out(await _page_for(ctx, page_id))


@router.post("/pages/{page_id}/facts", response_model=KnowledgePage, responses={**_EDITOR, **_PAGE, 422: {"description": "Not something a page may say."}})
async def state_knowledge_fact(page_id: str, body: KnowledgeStatement, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgePage:
    """Adds a line the editor states themselves. The page names them as its source. Saying the same again changes nothing."""
    _editor(ctx)
    page = await _page_for(ctx, page_id)
    statement = clean_statement(body.statement)
    if not statement:
        raise HTTPException(422, _NOT_A_STATEMENT)
    await knowledge.state_fact(ctx, page.id, statement)
    return _page_out(await _page_for(ctx, page_id))


@router.get("/review", response_model=KnowledgeReview)
async def list_facts_to_review(ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeReview:
    """Every fact that waits for a decision, beside the known one it repeats, changes or contradicts. Nothing for anyone who is not a knowledge editor."""
    if not may_edit_knowledge(ctx, settings):
        return KnowledgeReview(can_edit=False)
    facts = await knowledge_store.get().facts(ctx["tenant"], undecided=True, limit=REVIEW_READ)
    waiting = [f for f in facts if _sees(ctx, f.domains)]
    return KnowledgeReview(can_edit=True, facts=await _with_others(ctx, waiting[:REVIEW_LIMIT]), more=len(waiting) > REVIEW_LIMIT)


@router.post(
    "/facts/{fact_id}/decide",
    response_model=KnowledgeFact,
    responses={**_EDITOR, 404: {"description": "No such fact for this caller."}, 409: {"description": "Somebody decided it meanwhile, or the page named has other readers."}},
)
async def decide_knowledge_fact(fact_id: str, body: KnowledgeDecision, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeFact:
    """A knowledge editor accepts a fact (as it is, in their own words, or in place of the one it changes), rejects it, or takes a decision back. The page readers see changes only when it
    is published."""
    _editor(ctx)
    store, tenant = knowledge_store.get(), ctx["tenant"]
    fact = next(iter(await store.facts(tenant, ids=[fact_id])), None)
    if fact is None or not _sees(ctx, fact.domains):
        raise HTTPException(404, "no such fact")
    accepting = body.decision == "accept"
    statement = clean_statement(body.statement) if accepting and body.statement else None
    if statement == "":
        raise HTTPException(422, _NOT_A_STATEMENT)
    if accepting and body.replaces and not await _may_replace(ctx, fact):
        raise HTTPException(409, "The fact it would replace is on a page you may not change.")
    decided = await knowledge.decide(ctx, fact_id, body.decision, statement=statement, page_id=body.page_id if accepting else None, replaces=accepting and body.replaces)
    if decided is None:
        raise HTTPException(409, "It was decided meanwhile, or that page has other readers. Read the list again.")
    return (await _with_others(ctx, [decided]))[0]


async def _may_replace(ctx: SecurityCtx, fact: Fact) -> bool:
    others = await knowledge_store.get().facts(ctx["tenant"], ids=[fact.other_id]) if fact.other_id else []
    return bool(others) and _sees(ctx, others[0].domains)


@router.get("/documents", response_model=KnowledgeDocumentList)
async def list_read_documents(ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeDocumentList:
    """The documents read for the pages, and how the reading went. Nothing for anyone who is not a knowledge editor."""
    if not may_edit_knowledge(ctx, settings):
        return KnowledgeDocumentList(can_edit=False)
    documents = [d for d in await knowledge_store.get().documents(ctx["tenant"], DOCUMENT_LIMIT) if _sees(ctx, d.domains)]
    return KnowledgeDocumentList(
        can_edit=True, documents=[_status_out(d) for d in documents]
    )


def _status_out(doc: KnowledgeDocument) -> KnowledgeDocumentStatus:
    return KnowledgeDocumentStatus.model_validate({**asdict(doc), "domains": list(doc.domains) if doc.domains else None, "changed": doc.replaces is not None})


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentText, responses={404: {"description": "No such document for this caller."}})
async def read_knowledge_document(document_id: str, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeDocumentText:
    """The text of a document the pages were read from, with the sentences published pages quote. For a knowledge editor, and for staff once a page they may read quotes it."""
    store, tenant = knowledge_store.get(), ctx["tenant"]
    doc = (await store.texts(tenant, [document_id])).get(document_id)
    if doc is None or not _sees(ctx, doc.domains) or not _opens_documents(ctx):
        raise HTTPException(404, _NO_DOCUMENT)
    can_edit = may_edit_knowledge(ctx, settings)
    quotes = await knowledge.quotes_on_pages(tenant, doc, [p for p in await store.pages(tenant) if _sees(ctx, p.domains)])
    if not quotes and not can_edit:
        raise HTTPException(404, _NO_DOCUMENT)
    return KnowledgeDocumentText(
        id=doc.id, title=doc.title, domains=list(doc.domains) if doc.domains else None, queued_at=doc.queued_at, unread=doc.unread, can_edit=can_edit,
        # Kept as it was uploaded, so it is masked here, as a tool's output is on its way to a person.
        blocks=[KnowledgeBlock(kind=b.kind, level=b.level, first=b.first, sentences=[scrub(s) for s in b.sentences]) for b in blocks_of(doc.sentences, doc.starts)],
        quotes=[KnowledgeQuote(fact_id=f.id, page_id=p.id, page_title=_title(p, can_edit=can_edit), first=f.sentence or 0, last=quote_ends(f.quote or "", doc.sentences, f.sentence or 0)) for f, p in quotes],
    )


@router.get("/documents/{document_id}/changes", response_model=KnowledgeDocumentChanges, responses={404: {"description": "No such document for this caller."}})
async def read_document_changes(document_id: str, ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeDocumentChanges:
    """What this document changes: every page it says something on, what it adds there, what it contradicts or replaces, and which lines it no longer supports. A knowledge editor only."""
    _editor(ctx)
    store, tenant = knowledge_store.get(), ctx["tenant"]
    doc = next(iter(await store.documents(tenant, 1, document_id=document_id)), None)
    if doc is None or not _sees(ctx, doc.domains):
        raise HTTPException(404, _NO_DOCUMENT)
    said = await _with_others(ctx, [f for f in await store.facts(tenant, source=doc.source) if f.state != "rejected"])
    by_page: dict[str, list[KnowledgeFact]] = {}
    for fact in said:
        for page_id in dict.fromkeys((fact.page_id, *([fact.other.page_id] if fact.other else []))):  # the page it contradicts too, when other people read that one
            by_page.setdefault(page_id, []).append(fact)
    pages = [KnowledgePageChanges(page=_page_out(p), facts=by_page[p.id]) for p in await store.pages(tenant) if p.id in by_page]
    pages.sort(key=lambda p: not any(f.gone or f.relation in ("replaces", "conflicts") for f in p.facts))
    return KnowledgeDocumentChanges(document=_status_out(doc), pages=pages)


@router.get("/map", response_model=KnowledgeMap)
async def read_knowledge_map(ctx: SecurityCtx = Depends(get_ctx)) -> KnowledgeMap:
    """The pages this caller may read and what connects them: a document that says something on both, or a contradiction between them."""
    can_edit = may_edit_knowledge(ctx, settings)
    store, tenant = knowledge_store.get(), ctx["tenant"]
    pages = [p for p in await store.pages(tenant) if _sees(ctx, p.domains) and (can_edit or p.published_version)]
    shown = {p.id for p in pages}
    links = [KnowledgeLink(a=x.a, b=x.b, documents=list(x.documents), conflicts=x.conflicts if can_edit else 0) for x in await store.links(tenant) if {x.a, x.b} <= shown and (can_edit or x.documents)]
    return KnowledgeMap(can_edit=can_edit, pages=[_page_out(p) if can_edit else _published_out(p) for p in pages], links=links)


async def _settled(ctx: SecurityCtx, thread_id: str, domain: str) -> bool:
    """Checks that an editor may draft from this conversation; returns whether it is their own."""
    _editor(ctx)
    may_read = await sessions.authorize(ctx, thread_id, domain, Action.READ)
    if not may_read.allowed:
        raise HTTPException(404, "session not found")
    if not is_read([domain], [], settings):
        raise HTTPException(409, "Knowledge pages are not turned on for this assistant.")
    if await turn_queue.get().turn_in_flight(thread_id) is not None or await get_pending_approval(thread_id) is not None:
        raise HTTPException(409, "The conversation is not settled yet: something in it is still running or waiting for an answer.")
    return may_read.basis == "owner"


_THREAD: dict[int | str, dict[str, Any]] = {404: {"description": "No such conversation for this caller."}, 409: {"description": "Not settled yet, or knowledge pages are not turned on for its assistant."}}


@router.post("/drafts", response_model=KnowledgeDraftList, responses={**_EDITOR, **_THREAD, 503: {"description": "The model, or the spending limit, said no."}})
async def draft_from_conversation(body: KnowledgeDraftRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> KnowledgeDraftList:
    """Reads what the PEOPLE in a settled conversation stated as a rule or a decision, never what the assistant answered, and stores nothing. It spends a model call or two."""
    own = await _settled(ctx, body.thread_id, domain)
    try:
        drafts = await knowledge_drafts.propose(ctx, body.thread_id, domain, own=own)
    except Exception as exc:
        logger.warning("knowledge_drafts_failed", extra={"error_class": type(exc).__name__})
        raise HTTPException(503, str(exc) if isinstance(exc, ReadingStoppedError) else "The conversation could not be read now. Try again.") from exc
    return KnowledgeDraftList(drafts=[
        KnowledgeDraft(
            statement=d.fact.statement, quote=d.fact.quote, said_by=d.said_by, page_title=d.fact.page_title, relation=d.fact.relation if d.other and _sees(ctx, d.other.domains) else "new",
            other=_fact_out(d.other, {}) if d.other and _sees(ctx, d.other.domains) else None,
        )
        for d in drafts
    ])


@router.post("/drafts/keep", response_model=KnowledgeDraftsKept, responses={**_EDITOR, **_THREAD})
async def keep_drafts(body: KnowledgeDraftKeep, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> KnowledgeDraftsKept:
    """Puts the drafts the editor picked on the review list, each checked against the conversation again. Nothing is published."""
    own = await _settled(ctx, body.thread_id, domain)
    chosen = [knowledge_drafts.Chosen(statement=d.statement, quote=d.quote, page_title=d.page_title, relation=d.relation, other_id=d.other_id) for d in body.drafts]
    return KnowledgeDraftsKept(kept=await knowledge_drafts.keep(ctx, body.thread_id, domain, chosen, own=own))


@router.get("/export", response_class=Response, responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}, "description": "A zip of Markdown files."}})
async def export_knowledge_pages(ctx: SecurityCtx = Depends(get_ctx)) -> Response:
    """Every published page this caller may read, as Markdown files with their sources quoted, in a zip with an index."""
    pages = [p for p in await knowledge_store.get().pages(ctx["tenant"]) if p.published_version and _sees(ctx, p.domains)]
    return Response(await knowledge.export(ctx, pages), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="knowledge-pages.zip"', "Cache-Control": "no-store"})
