"""`POST /v1/system-runs` — a deployment's own pipeline starts an agent turn with no person asking (specs/032; docs/ACCESS_PATTERNS.md 143 to 145).

The rules are `app/agent/runtime/system_runs.py`'s; this is the HTTP shape. The caller is a service account whose verified token carries a role the operator named
(`SYSTEM_RUN_ROLES`); everything else is a 403, the same for every reason. The turn is published like any other (this API is the only producer of the queue) and runs on the
attended path: a write pauses for an approver of the domain. Nothing streams back: nobody is waiting, the team is told of a pause in its channel.
"""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.adapters.inbound.api.deps import get_ctx, get_domain
from app.adapters.inbound.api.schemas import SystemRunRequest, SystemRunResponse
from app.agent.runtime import system_runs
from app.core.security import SecurityCtx

router = APIRouter(tags=["system-runs"])

_REFUSALS: dict[int | str, dict[str, Any]] = {
    403: {"description": "Not a service account the operator named for system runs in this domain (every reason reads the same)."},
    422: {"description": "A playbook that is not one of the domain's skills, a reference with characters outside the allowed set, or a label outside the list."},
    429: {"description": "The tenant is at its cap: too many runs started in the last hour, or too many in progress or waiting for an answer. Try again when the team has caught up."},
}


@router.post("/v1/system-runs", status_code=202, response_model=SystemRunResponse, responses=_REFUSALS)
async def start_system_run(req: SystemRunRequest, ctx: SecurityCtx = Depends(get_ctx), domain: str = Depends(get_domain)) -> SystemRunResponse:
    """Start the run for one event, or say it already started. The agent follows the named skill for the referenced item; its writes pause for an approver of the domain
    (never the caller, who must not hold an approver role), and the pause is posted to the tenant's team channel. A pause nobody answers in `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` is
    cancelled, never approved. Sending the same event again returns `started: false` and runs nothing."""
    try:
        run = await system_runs.start(ctx, domain, playbook=req.playbook, ref=req.ref, labels=req.labels, autonomous=req.autonomous)
    except system_runs.SystemRunRefusedError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from exc
    return SystemRunResponse(thread_id=run.thread_id, request_id=run.request_id, started=run.started)
