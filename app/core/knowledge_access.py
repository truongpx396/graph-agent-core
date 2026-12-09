"""Who may change a tenant's knowledge base through the API (docs/ACCESS_PATTERNS.md 169).

`POST /ingest/upload` and `DELETE /ingest/documents` check that the caller is a person of the tenant and nothing more, so anyone who could sign in could add a document the
agents then quote as company policy, or delete the company's. Harmless while a tenant held one company's staff; not once customers are people of it. One pure, default-deny
rule: the caller's VERIFIED roles (pattern 140) must include one the operator named in `KNOWLEDGE_EDITOR_ROLES`. With none named, nobody may.

Header mode is the exception, on purpose: it has no verified identity (the caller names their own tenant, and no role ever arrives), so there is nothing to gate on and the
whole API is open to whoever reaches it. It is a development and test mode, never one a customer can be let into.
"""
from app.core.config import Settings
from app.core.security import SecurityCtx, roles_of
from app.core.session_access import split_names

KNOWLEDGE_EDITOR_ONLY = "Only a knowledge-base editor may change the knowledge base."


def may_edit_knowledge(ctx: SecurityCtx, s: Settings) -> bool:
    """Read from the settings on every call, like the access rules everywhere else: a changed role takes effect at the person's next token."""
    if s.auth_mode == "headers":
        return True
    return bool(roles_of(ctx) & split_names(s.knowledge_editor_roles))
