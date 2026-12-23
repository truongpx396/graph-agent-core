"""Discovery: what this deployment offers (`GET /v1/runtime`, specs/025). Behind the same identity as everything else: it names every tool."""
from fastapi import APIRouter, Depends

from app.adapters.inbound.api.deps import get_ctx
from app.adapters.inbound.api.openapi import API_VERSION
from app.adapters.inbound.api.schemas import RuntimeCard
from app.agent.runtime import discovery
from app.core.config import settings
from app.core.domain_access import is_enabled, may_open_domain
from app.core.security import SecurityCtx

router = APIRouter()


@router.get("/v1/runtime", response_model=RuntimeCard, tags=["runtime"])
async def runtime(ctx: SecurityCtx = Depends(get_ctx)) -> RuntimeCard:
    """The agents (domains) this runtime serves with their tools and tiers, what it supports, and what it does not. A client switches features on
    from this and hardcodes none of it. Only the agents the caller may open: a customer's list holds the customer-facing ones (pattern 172)."""
    return discovery.runtime_card(
        version=API_VERSION,
        api="/openapi.json",
        auth_mode=settings.auth_mode,
        may_open=lambda audience: may_open_domain(audience, ctx, settings),
        enabled=lambda name: is_enabled(name, settings),
    )  # type: ignore[return-value]  # response_model coerces the dict
