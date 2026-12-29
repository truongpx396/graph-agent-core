"""`/v1/apps` — the connected apps a person can browse, connect and manage (specs/038 contracts/http-api.md). The rules are the connected apps
package's (`packages/connections`), reached through `app/connections_integration`; this is the HTTP shape.

Staff only, like the Connectors page: an app connected here acts as a person or as the team, which is the team's business and never a customer's
(pattern 172). The logo is the exception: it carries nothing personal and an `<img>` cannot send a token, so it is public at the front door.
"""
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from fastapi.responses import JSONResponse, RedirectResponse

from app.adapters.inbound.api.deps import get_staff_ctx
from app.adapters.inbound.api.schemas import (
    AppAccount,
    AppAccountChange,
    AppChoice,
    AppChoices,
    AppChoose,
    AppConnectRequest,
    AppConnectStarted,
    AppDetailResponse,
    AppDisconnected,
    AppReconnectRequest,
    AppsResponse,
)
from app.connections_integration import http as apps
from app.core.security import SecurityCtx

router = APIRouter(tags=["apps"])

AppId = Annotated[str, Path(pattern=r"^[a-z][a-z0-9]{0,31}$", description="The app's id, as `GET /v1/apps` lists it.")]
ConnectionId = Annotated[str, Path(max_length=64, description="The account's id, as the app's page lists it.")]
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


# Beside `/v1/apps/{app_id}/logo` the paths differ only in their last part, so neither shadows the other; `oauth` is never a catalog id.
@router.get(
    "/v1/apps/oauth/callback", response_class=RedirectResponse, status_code=303,
    responses={303: {"description": "Back to `return_to`, with `connected=<app>` `choose=<key>&app=<app>` or `connect_error=<kind>` in its fragment's query."}},
)
async def oauth_callback(request: Request, ca_flow: Annotated[str | None, Cookie(include_in_schema=False)] = None) -> RedirectResponse:
    """Where the provider sends the browser after its sign-in. Needs no identity: the flow it finishes says whose it is, and it is honoured only
    in the browser that started it (the `ca_flow` cookie). Always answers 303; nothing is stored on any failure. Charged to the caller's address at the door."""
    query = {key: value[:2000] for key, value in request.query_params.items() if key in ("state", "code", "error")}
    done = await apps.complete_connect(query, ca_flow)
    response = RedirectResponse(done.redirect(), status_code=303)
    response.delete_cookie(apps.COOKIE_NAME, path=apps.COOKIE_PATH, secure=True, httponly=True, samesite="lax")
    return response


@router.post(
    "/v1/apps/{app_id}/connections",
    response_model=AppConnectStarted,
    responses={
        201: {"model": AppAccount, "description": "A `secret` app: the account, checked with the provider and stored."},
        **_NOT_STAFF,
        403: {"description": "Not staff, or `team` without `can_manage_team`."},
        404: {"description": "This deployment does not offer that app."},
        409: {"description": "The app is not set up, does not allow that scope, or is connected the other way (sign-in or secret)."},
        422: {"description": "`return_to` is not a path on this site, or the provider refused the secret."},
    },
)
async def connect(app_id: AppId, req: AppConnectRequest, ctx: SecurityCtx = Depends(get_staff_ctx)) -> Response:
    """Connect an account. An `oauth2` app answers 200 with the provider's sign-in page and sets the `ca_flow` cookie that binds the flow to this
    browser; a `secret` app takes `secret`, checks it with the provider and answers 201 with the account."""
    try:
        if req.secret is not None:
            account = await apps.connect_secret(ctx, app_id, scope=req.scope, secret=req.secret)
            return JSONResponse(AppAccount.model_validate(asdict(account)).model_dump(mode="json"), status_code=201)
        started = await apps.start_connect(ctx, app_id, scope=req.scope, return_to=req.return_to)
    except apps.AppNotOfferedError as exc:
        raise HTTPException(status_code=404, detail="This deployment does not offer that app.") from exc
    except apps.ConnectRefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return _sign_in(started)


def _sign_in(started: apps.Started) -> Response:
    response = JSONResponse(AppConnectStarted(authorize_url=started.authorize_url).model_dump())
    response.set_cookie(
        apps.COOKIE_NAME, started.cookie, max_age=started.cookie_max_age, path=apps.COOKIE_PATH, secure=True, httponly=True, samesite="lax",
    )
    return response


ChoiceKey = Annotated[str, Path(min_length=20, max_length=100, pattern=r"^[A-Za-z0-9_-]+$", description="The `choose` value the callback came back with.")]
_NO_CHOICE: dict[int | str, dict[str, Any]] = {**_NOT_STAFF, 404: {"description": "It ran out (ten minutes), was used, or was started by somebody else."}}


def _no_choice() -> HTTPException:
    return HTTPException(status_code=404, detail="That choice has run out. Connect again.")


@router.get("/v1/apps/{app_id}/choices/{choice}", response_model=AppChoices, responses=_NO_CHOICE)
async def list_choices(app_id: AppId, choice: ChoiceKey, ctx: SecurityCtx = Depends(get_staff_ctx)) -> AppChoices:
    """The accounts one sign-in gave, when it gave several (the Facebook Pages a person manages). Only for the person who started it."""
    try:
        found = await apps.choices(ctx, app_id, choice)
    except apps.AccountNotFoundError as exc:
        raise _no_choice() from exc
    return AppChoices(accounts=[AppChoice(id=one, name=name) for one, name in found])


@router.post(
    "/v1/apps/{app_id}/choices/{choice}", response_model=AppAccount, status_code=201,
    responses={**_NO_CHOICE, 403: {"description": "Not staff, or no longer one who may connect for the team."}, 409: {"description": "The app is no longer set up."}},
)
async def choose(app_id: AppId, choice: ChoiceKey, req: AppChoose, ctx: SecurityCtx = Depends(get_staff_ctx)) -> AppAccount:
    """Connect one of them. The choice is spent: another account of the same sign-in is another connect."""
    try:
        account = await apps.choose(ctx, app_id, choice, req.account_id)
    except (apps.AccountNotFoundError, apps.AppNotOfferedError) as exc:
        raise _no_choice() from exc
    except apps.ConnectRefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return AppAccount.model_validate(asdict(account))


# One answer for an account that does not exist, one of somebody else and a team account the caller may not manage: it must not say which.
_NO_ACCOUNT: dict[int | str, dict[str, Any]] = {**_NOT_STAFF, 404: {"description": "No such account of yours (or of the team's, for someone who may manage it)."}}


def _no_account() -> HTTPException:
    return HTTPException(status_code=404, detail="There is no such account of yours.")


@router.patch(
    "/v1/apps/connections/{connection_id}", response_model=AppAccount,
    responses={**_NO_ACCOUNT, 422: {"description": "Nothing to change, a name that is not 1 to 60 characters, or `in_use: false`."}},
)
async def change_account(connection_id: ConnectionId, req: AppAccountChange, ctx: SecurityCtx = Depends(get_staff_ctx)) -> AppAccount:
    """Rename an account, or make it the one the agent uses for its app, or both."""
    named = "label" in req.model_fields_set
    if not named and not req.in_use:
        raise HTTPException(status_code=422, detail="Say what to change: `label`, `in_use`, or both.")
    try:
        account = await apps.change_account(ctx, connection_id, label=req.label if named else apps.KEEP_NAME, choose=bool(req.in_use))
    except (apps.AccountNotFoundError, apps.AppNotOfferedError) as exc:
        raise _no_account() from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="A name is 1 to 60 characters.") from exc
    return AppAccount.model_validate(asdict(account))


@router.delete("/v1/apps/connections/{connection_id}", response_model=AppDisconnected, responses=_NO_ACCOUNT)
async def disconnect(connection_id: ConnectionId, ctx: SecurityCtx = Depends(get_staff_ctx)) -> AppDisconnected:
    """Withdraw the access at the provider where that is possible, and delete the stored credentials whatever the provider answers."""
    try:
        done = await apps.disconnect(ctx, connection_id)
    except apps.AccountNotFoundError as exc:
        raise _no_account() from exc
    return AppDisconnected.model_validate(asdict(done))


@router.post(
    "/v1/apps/connections/{connection_id}/reconnect", response_model=AppConnectStarted,
    responses={
        **_NO_ACCOUNT,
        409: {"description": "The app is not set up, or is connected with a pasted secret: connect it again with a new one."},
        422: {"description": "`return_to` is not a path on this site."},
    },
)
async def reconnect(connection_id: ConnectionId, req: AppReconnectRequest, ctx: SecurityCtx = Depends(get_staff_ctx)) -> Response:
    """Sign in again for an account that stopped working. Answers as a connect does (the sign-in page, and the `ca_flow` cookie); the same account comes
    back working, with its name. Signing in to another account changes nothing (`connect_error=other_account`)."""
    try:
        started = await apps.start_reconnect(ctx, connection_id, return_to=req.return_to)
    except (apps.AccountNotFoundError, apps.AppNotOfferedError) as exc:
        raise _no_account() from exc
    except apps.ConnectRefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    return _sign_in(started)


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
