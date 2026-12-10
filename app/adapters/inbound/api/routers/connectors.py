"""`/v1/connectors` — where the caller's tenant's critical notices go (specs/029; docs/CHANNEL_PATTERNS.md 137). The rules are `app/agent/runtime/connectors.py`'s; this is the
HTTP shape: which refusal is which status. A credential is write-only: nothing here returns the webhook URL."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response

from app.adapters.inbound.api.deps import get_staff_ctx
from app.adapters.inbound.api.schemas import (
    ConnectorCreate,
    ConnectorsResponse,
    ConnectorTestResult,
    ConnectorUpdate,
    ConnectorView,
)
from app.agent.runtime import connectors
from app.core.security import SecurityCtx
from app.ports.outbound.connectors import Connector, DeliveryError

router = APIRouter(tags=["connectors"])

_REFUSALS: dict[int | str, dict[str, Any]] = {
    403: {"description": "The caller is not staff (`STAFF_ROLES`), or may read connectors but not change them (`CONNECTORS_ADMINS` names who may)."},
    404: {"description": "No such connector for this tenant (another tenant's id reads the same as an unknown one)."},
    422: {"description": "Not a Slack incoming-webhook URL, an unknown domain, or a name out of bounds."},
}


def _view(connector: Connector) -> ConnectorView:
    return ConnectorView(
        id=connector.id,
        kind=connector.kind,  # type: ignore[arg-type]  # the store holds only kinds this module accepted
        name=connector.name,
        webhook_hint=connector.secret_hint,
        domains=list(connector.domains),
        enabled=connector.enabled,
        updated_by=connector.updated_by,
        updated_at=connector.updated_at,
    )


def _refuse(exc: connectors.ConnectorError) -> HTTPException:
    status = {
        connectors.NotAllowedError: 403,
        connectors.NotFoundError: 404,
        connectors.InvalidError: 422,
        connectors.LimitReachedError: 409,
    }.get(type(exc), 400)
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/v1/connectors", response_model=ConnectorsResponse)
async def list_connectors(ctx: SecurityCtx = Depends(get_staff_ctx)) -> ConnectorsResponse:
    """The caller's tenant's connectors, and whether this caller may change them. Every person of the tenant sees the same list; a webhook URL is never in it."""
    try:
        listed = await connectors.list_connectors(ctx)
    except connectors.ConnectorError as exc:
        raise _refuse(exc) from exc
    return ConnectorsResponse(connectors=[_view(c) for c in listed.connectors], can_edit=listed.can_edit)


@router.post("/v1/connectors", status_code=201, response_model=ConnectorView, responses={**_REFUSALS, 409: {"description": "The tenant already has the most connectors it may."}})
async def create_connector(req: ConnectorCreate, ctx: SecurityCtx = Depends(get_staff_ctx)) -> ConnectorView:
    """Set up a Slack channel for the tenant's critical notices: the escalations, handoffs and incidents the support, sales and ops agents already send to the team channel.
    The webhook URL must be on `hooks.slack.com`; it is stored and not returned again. Nothing is sent until a notice happens (use the test route to check it now)."""
    try:
        created = await connectors.create_connector(ctx, kind=req.kind, name=req.name, webhook_url=req.webhook_url, domain_names=req.domains, enabled=req.enabled)
    except connectors.ConnectorError as exc:
        raise _refuse(exc) from exc
    return _view(created)


@router.put("/v1/connectors/{connector_id}", response_model=ConnectorView, responses=_REFUSALS)
async def update_connector(connector_id: str, req: ConnectorUpdate, ctx: SecurityCtx = Depends(get_staff_ctx)) -> ConnectorView:
    """Change a connector: its label, the agents it carries, whether it is on, and, only if `webhook_url` is given, its URL."""
    try:
        updated = await connectors.update_connector(ctx, connector_id, name=req.name, webhook_url=req.webhook_url, domain_names=req.domains, enabled=req.enabled)
    except connectors.ConnectorError as exc:
        raise _refuse(exc) from exc
    return _view(updated)


@router.delete("/v1/connectors/{connector_id}", status_code=204, response_class=Response, responses={403: _REFUSALS[403], 404: _REFUSALS[404]})
async def delete_connector(connector_id: str, ctx: SecurityCtx = Depends(get_staff_ctx)) -> Response:
    """Remove a connector and the webhook URL stored with it."""
    try:
        await connectors.delete_connector(ctx, connector_id)
    except connectors.ConnectorError as exc:
        raise _refuse(exc) from exc
    return Response(status_code=204)


@router.post("/v1/connectors/{connector_id}/test", response_model=ConnectorTestResult, responses={403: _REFUSALS[403], 404: _REFUSALS[404]})
async def test_connector(connector_id: str, ctx: SecurityCtx = Depends(get_staff_ctx)) -> ConnectorTestResult:
    """Send one message through the connector now. The answer is 200 either way: `delivered` says whether Slack took it, and `detail` why not."""
    try:
        await connectors.send_test(ctx, connector_id)
    except connectors.ConnectorError as exc:
        raise _refuse(exc) from exc
    except DeliveryError as exc:
        return ConnectorTestResult(delivered=False, detail=str(exc))
    return ConnectorTestResult(delivered=True, detail=None)
