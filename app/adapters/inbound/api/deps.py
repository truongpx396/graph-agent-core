"""Request dependencies shared by every router: who is calling (`get_ctx`) and which domain they mean
(`get_domain`).

## Identity: two modes, chosen by `AUTH_MODE` (specs/018)

`get_ctx` stamps a `SecurityCtx` (app/core/security.py) from one of two sources; which one is a setting, never
an inference.

**`identity` (the default).** The front door (the authlimit service in front of this API) verifies a person's
access token and adds a short-lived signed identity to the request in `X-Internal-Identity`. This mode
verifies it (app/platform/internal_identity.py) and builds the ctx from its `tenant` and `sub` alone.
`X-Tenant-Id` and `X-Principal-Id` are IGNORED, so a client sending them gains nothing, and a request with no
valid identity is refused: a 401, or a 503 when the keys that would check it can't be confirmed current
(app/adapters/inbound/api/identity.py). No default tenant, no fallback to the headers.

**`headers`.** `X-Tenant-Id` and `X-Principal-Id` are trusted as sent, both required (a missing one is a 422
before the handler runs). Safe only where nothing a stranger controls can reach this API: the hermetic tests,
and the API alone on a developer's machine. It is announced loudly (a startup warning, the gauge
`agent_api_auth_mode`, the alert `ApiHeaderAuthMode`) because the mistake it invites is a deployment that
forgot to leave it. In either mode the app owes the right shape at the boundary: never a client-settable body
field, never a default identity, never a ctx the caller wrote.

`valid_ctx` (app/core/security.py) is what every consumer still fails closed on: an identity-mode ctx is valid
by construction (the verifier refuses an empty tenant or subject); a header-mode ctx may carry an empty
string, which the consumers refuse.
"""
import logging
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException
from fastapi.exceptions import RequestValidationError

from app.adapters.inbound.api import identity
from app.core import log_context, metrics
from app.core.config import settings
from app.core.domain_access import NOT_STAFF, is_enabled, is_staff, may_open_domain
from app.core.security import SecurityCtx
from app.domains.registry import DOMAINS
from app.platform.internal_identity import Identity

logger = logging.getLogger(__name__)


def _missing_header(name: str) -> dict[str, Any]:
    """The entry FastAPI itself reports for a required header that was not sent (so header mode's 422 is unchanged by being optional here)."""
    return {"type": "missing", "loc": ("header", name), "msg": "Field required", "input": None}


async def get_ctx(
    x_tenant_id: Annotated[str | None, Header(description="Header mode only: the tenant, as sent. Ignored in identity mode.")] = None,
    x_principal_id: Annotated[str | None, Header(description="Header mode only: the principal, as sent. Ignored in identity mode.")] = None,
    x_internal_identity: Annotated[
        str | None, Header(description="Identity mode only: the front door's signed identity. Never send it yourself; the front door overwrites it.")
    ] = None,
) -> SecurityCtx:
    """The caller, by the mode in force. The mode is read per request, so a test (or nothing else) can change it."""
    ctx = await _verified_ctx(x_tenant_id, x_principal_id, x_internal_identity)
    log_context.add(tenant=ctx["tenant"], principal=ctx["principal"])
    return ctx


async def _verified_ctx(x_tenant_id: str | None, x_principal_id: str | None, x_internal_identity: str | None) -> SecurityCtx:
    if settings.auth_mode == "headers":
        # Required in this mode, and FastAPI cannot know that when the other mode does not need them, so the check it would have made is made here
        # and reported in its own words: a request missing either never reaches an endpoint, naming exactly the headers it lacked.
        absent = [name for name, value in (("x-tenant-id", x_tenant_id), ("x-principal-id", x_principal_id)) if value is None]
        if absent:
            raise RequestValidationError([_missing_header(name) for name in absent])
        return {"tenant": x_tenant_id or "", "principal": x_principal_id or "", "claims": {}}

    verdict = await identity.verifier().verify(x_internal_identity)
    if isinstance(verdict, Identity):
        # The display name is for wording a notice another person reads ("escalated by Priya"); nothing is decided on it (app/core/security.py).
        claims: dict[str, Any] = {"name": verdict.name} if verdict.name else {}
        if verdict.roles:
            claims["roles"] = list(verdict.roles)  # from the signed identity only: header mode and a client's own headers never carry a role (specs/031)
        return {"tenant": verdict.tenant, "principal": verdict.principal, "claims": claims}
    raise identity.refusal_for(verdict)


def openable_domains(ctx: SecurityCtx) -> list[str]:
    """The domains this caller may open, by audience (docs/ACCESS_PATTERNS.md 172)."""
    return [name for name, (manifest, _) in DOMAINS.items() if is_enabled(name, settings) and may_open_domain(manifest.audience, ctx, settings)]


async def get_staff_ctx(ctx: SecurityCtx = Depends(get_ctx)) -> SecurityCtx:
    """`get_ctx` for what is the team's alone, the routes that are about the tenant and not about one conversation: its connectors, its notices, what it spends. A customer
    of the tenant is a person of it (pattern 172), so without this they could list the team's Slack channels. Refused as forbidden, not as unknown: these routes are not secret."""
    if not is_staff(ctx, settings):
        metrics.agent_domain_access_total.labels(audience="staff", outcome="denied").inc()
        raise HTTPException(403, NOT_STAFF)
    return ctx


async def get_domain(
    x_domain: str = Header(
        "ecorp",
        description=(
            "Which domain (app/domains/registry.py) this turn runs against. "
            "Read by every chat endpoint below (all of them queued)."
        ),
    ),
    ctx: SecurityCtx = Depends(get_ctx),
) -> str:
    """Unlike `get_ctx`'s headers, this one defaults rather than fails
    closed — an absent `X-Domain` is the normal case (every caller before
    this existed), so it behaves as before: Ecorp. An UNKNOWN domain is
    still fail-loud (422 here, vs. resolve_domain's startup crash) —
    without this check a typo'd domain would publish onto a requests stream
    no worker pool reads, hanging silently until the caller gives up.

    A domain the caller may not open (`app/core/domain_access.py`) is answered exactly like one that does not exist, listing only the domains they may: the refusal tells a
    customer nothing about the team's assistants, and nothing is queued or read."""
    openable = openable_domains(ctx)
    if x_domain not in openable:
        if x_domain in DOMAINS:
            metrics.agent_domain_access_total.labels(audience=DOMAINS[x_domain][0].audience, outcome="denied").inc()
            logger.warning("domain_access_denied", extra={"domain": x_domain})
        raise HTTPException(422, f"Unknown X-Domain {x_domain!r} — must be one of: {', '.join(sorted(openable))}")
    log_context.add(domain=x_domain)
    return x_domain
