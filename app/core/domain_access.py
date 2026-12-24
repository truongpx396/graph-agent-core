"""Which domains a person may open (docs/ACCESS_PATTERNS.md 172).

Until now a domain was a choice of agent, not a boundary: any signed-in person of a tenant could name any domain in `X-Domain` and talk to its tools. That held while a tenant's
people were its staff. A customer-facing domain (`audience="public"`) makes the tenant's people two kinds, and the customer must not reach Ecorp's employee directory by
changing a header.

One pure, default-deny rule over the verified roles (pattern 140), so it can be tested exhaustively and cannot fail open on a network blip:

- a PUBLIC domain is open to any signed-in person of the tenant;
- a STAFF domain is open to a person holding one of `STAFF_ROLES`.

Three cases are open on purpose, each because something else already decides: `STAFF_ROLES` empty (a deployment with no customers behaves as before; the operator turns the
check on by naming the role), header mode (no verified identity at all, a development and test mode, never one a customer can be let into), and a registered platform's user
(specs/026: the front door limits the domains each platform may reach and signs for its users, who hold no role here).
"""
from __future__ import annotations

from app.core.config import Settings
from app.core.security import SecurityCtx, roles_of
from app.core.session_access import split_names

# Joins a platform's name to its user's id in the tenant and principal the front door signs (specs/026). Held equal to the front door's by tests/core/test_domain_access.py.
PLATFORM_ID_SEPARATOR = "~"

NOT_STAFF = "This assistant is for the team."


def is_platform_user(ctx: SecurityCtx) -> bool:
    return any(PLATFORM_ID_SEPARATOR in value for value in (ctx["tenant"], ctx["principal"]))


def may_open_domain(audience: str, ctx: SecurityCtx, s: Settings) -> bool:
    """Read from the settings on every call, like the access rules everywhere else: a changed role takes effect at the person's next token."""
    if audience == "public":
        return True
    staff = split_names(s.staff_roles)
    if not staff or s.auth_mode == "headers" or is_platform_user(ctx):
        return True
    return bool(roles_of(ctx) & staff)


def is_enabled(name: str, s: Settings) -> bool:
    """Whether this deployment shows the domain at all (`ENABLED_DOMAINS`; empty shows every one). Checked before the audience: a domain that is not enabled is not there for anyone."""
    enabled = split_names(s.enabled_domains)
    return not enabled or name in enabled


def is_staff(ctx: SecurityCtx, s: Settings) -> bool:
    """May this person reach what is the team's alone (a staff domain, the connectors, the notices and the usage page)?"""
    return may_open_domain("staff", ctx, s)
