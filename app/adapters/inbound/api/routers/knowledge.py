"""`/v1/knowledge/...`: knowledge pages (specs/039; docs/RETRIEVAL_AND_MODEL_PATTERNS.md 224).

Two kinds of caller. Anyone may read a PUBLISHED page of an assistant they may open: they are answered from it already. A knowledge editor (`KNOWLEDGE_EDITOR_ROLES`) who may open one also
sees its drafts, decides on facts and publishes. A page a person may not see is answered as one that does not exist, and a request that names a fact or a page is checked against the page's
own audience here, before anything is changed.
"""
import uuid
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response

from app.adapters.inbound.api.deps import get_ctx, openable_domains
from app.adapters.inbound.api.schemas import (
    KnowledgeDecision,
    KnowledgeDocumentList,
    KnowledgeDocumentStatus,
    KnowledgeFact,
    KnowledgeLine,
    KnowledgePage,
    KnowledgePageDetail,
    KnowledgePageList,
    KnowledgePagePublish,
    KnowledgePageRename,
    KnowledgePageStart,
    KnowledgeReview,
    KnowledgeStatement,
    KnowledgeVersion,
)
from app.core.config import settings
from app.core.knowledge_access import KNOWLEDGE_EDITOR_ONLY, may_edit_knowledge
from app.core.knowledge_pages import (
    clean_statement,
    clean_title,
    may_see,
    page_lines,
)
from app.core.security import SecurityCtx
from app.core.session_access import split_names
from app.domains.registry import DOMAINS
from app.knowledge import pages as knowledge
from app.ports.outbound.knowledge_pages import Fact, Page, knowledge_store

router = APIRouter(prefix="/v1/knowledge", tags=["knowledge"])

REVIEW_LIMIT = 300
REVIEW_READ = 2_000  # before what the caller may not see is taken out
DOCUMENT_LIMIT = 200
VERSION_LIMIT = 20
_EDITOR: dict[int | str, dict[str, Any]] = {403: {"description": "Not a knowledge editor."}}
_PAGE: dict[int | str, dict[str, Any]] = {404: {"description": "No such page for this caller."}}
_NO_PAGE = "no such page"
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


def _published_out(page: Page) -> KnowledgePage:
    """A page as somebody who does not edit sees it: that there is a draft, a conflict or a doubt about it is the editors' business."""
    return KnowledgePage(id=page.id, title=page.title, domains=list(page.domains) if page.domains else None, published_version=page.published_version, accepted=page.accepted)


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
    detail = KnowledgePageDetail(
        can_edit=can_edit, page=_page_out(page) if can_edit else _published_out(page), lines=[KnowledgeLine.model_validate(line) for line in published.lines] if published else [],
        published_at=published.published_at if published else None, published_by=published.published_by if published else None,
    )
    if can_edit:
        facts = await store.facts(tenant, page_id=page.id)
        detail.draft = [KnowledgeLine.model_validate(line) for line in page_lines(facts)]
        detail.facts = await _with_others(ctx, await store.facts(tenant, page_id=page.id, undecided=True))
        detail.versions = [KnowledgeVersion(version=v.version, published_by=v.published_by, published_at=v.published_at, reason=v.reason) for v in await store.versions(tenant, page.id, VERSION_LIMIT)]
    return detail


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
        can_edit=True, documents=[KnowledgeDocumentStatus.model_validate({**asdict(d), "domains": list(d.domains) if d.domains else None, "changed": d.replaces is not None}) for d in documents]
    )


@router.get("/export", response_class=Response, responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}, "description": "A zip of Markdown files."}})
async def export_knowledge_pages(ctx: SecurityCtx = Depends(get_ctx)) -> Response:
    """Every published page this caller may read, as Markdown files with their sources quoted, in a zip with an index."""
    pages = [p for p in await knowledge_store.get().pages(ctx["tenant"]) if p.published_version and _sees(ctx, p.domains)]
    return Response(await knowledge.export(ctx, pages), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="knowledge-pages.zip"', "Cache-Control": "no-store"})
