"""`/v1/apps` — the connected apps a person can browse, connect and manage (specs/038 contracts/http-api.md). The rules are the connected apps
package's (`packages/connections`), reached through `app/connections_integration`; this is the HTTP shape.

Staff only, like the Connectors page: an app connected here acts as a person or as the team, which is the team's business and never a customer's
(pattern 172). The logo is the exception: it carries nothing personal and an `<img>` cannot send a token, so it is public at the front door.
"""
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response

from app.adapters.inbound.api.deps import get_staff_ctx
from app.adapters.inbound.api.schemas import AppDetailResponse, AppsResponse
from app.connections_integration import http as apps
from app.core.security import SecurityCtx

router = APIRouter(tags=["apps"])

AppId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9]{1,31}$", description="The app's id, as `GET /v1/apps` lists it.")]
_NOT_STAFF: dict[int | str, dict[str, Any]] = {403: {"description": "The caller is not staff (`STAFF_ROLES`)."}}
# An SVG opened on its own is a document that could run script; this one never has any, and these headers say so to the browser too.
_SVG_HEADERS = {
    "Cache-Control": "public, max-age=86400",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
    "X-Content-Type-Options": "nosniff",
}


@router.get("/v1/apps", response_model=AppsResponse, responses=_NOT_STAFF)
async def list_apps(
    ctx: SecurityCtx = Depends(get_staff_ctx),
    q: Annotated[str | None, Query(max_length=apps.QUERY_MAX, description="Words in the app's name, id or description.")] = None,
    category: Annotated[str | None, Query(max_length=40, description="A category id from `categories`.")] = None,
    tab: Annotated[apps.Tab, Query(description="`connected`: apps with an account of yours or the team's; `shared`: with the team's.")] = "all",
) -> AppsResponse:
    """The apps this deployment offers, with each tab's and each category's count, and how many accounts the caller can use with each."""
    listed = await apps.list_apps(ctx, q=q, category=category, tab=tab)
    return AppsResponse.model_validate(asdict(listed))


@router.get("/v1/apps/{app_id}", response_model=AppDetailResponse, responses={**_NOT_STAFF, 404: {"description": "This deployment does not offer that app."}})
async def app_detail(app_id: AppId, ctx: SecurityCtx = Depends(get_staff_ctx)) -> AppDetailResponse:
    """An app's page: what it is, the caller's accounts and the team's, and every tool it gives the agent with its arguments."""
    try:
        detail = await apps.app_detail(ctx, app_id)
    except apps.AppNotOfferedError as exc:
        raise HTTPException(status_code=404, detail="This deployment does not offer that app.") from exc
    body = asdict(detail)
    body["accounts"] = {"yours": body.pop("yours"), "team": body.pop("team")}
    return AppDetailResponse.model_validate(body)


@router.get("/v1/apps/{app_id}/logo", response_class=Response, responses={200: {"content": {"image/svg+xml": {}}, "description": "The app's logo."}})
async def app_logo(app_id: AppId) -> Response:
    """The app's logo as an SVG. Needs no identity: it names a provider and nothing else."""
    return Response(content=apps.logo(app_id), media_type="image/svg+xml", headers=_SVG_HEADERS)
