"""SecurityCtx + Policy: this app's tenant/principal isolation axis (see
GRAPH_PATTERNS.md's "Multi-Tenant Isolation" pattern).

Scope: this is *authorization/isolation* — enforced as a store-level
pre-filter — not *authentication*. Nothing here verifies a password, JWT,
or session; `app/adapters/inbound/api/deps.py` reads tenant/principal from trusted headers
as the seam a real auth middleware replaces later, so that swap is a
gateway config change, not a rewrite.

Deliberately narrower than full RBAC: no `agent_role`/`allowed_tools` (no
such feature exists yet), no `trace_id` (covered by app/agent/graph/core.py's `run_id`).
`claims` is an opaque escape hatch, carried through but never branched on
here, for a future policy to use. Two keys are read. `name`, the person's display name (`clean_display_name`), only to word text another person reads; no
decision rests on it. `roles`, the role names the front door verified on the person's token (`clean_role_names`), which decide ONE thing: who may read,
continue or answer a conversation that is not their own, in a domain the operator declared shared (`app/core/session_access.py`, specs/031).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, TypedDict, TypeGuard

from app.core.config import MEMORY_RETENTION_DAYS


class SecurityCtx(TypedDict):
    """Stamped ONCE at the trusted boundary (app/adapters/inbound/api/deps.py's header
    extraction, or a local entry point like app/adapters/inbound/channels/cli/chat.py) — never by
    a graph node, never derived from message content or tool output. A ctx a
    caller could influence via the request body or conversation would be a
    privilege-escalation primitive, not a parameter."""

    tenant: str
    principal: str
    claims: dict[str, Any]  # opaque; two keys are read: `name` (for wording a notice, decides nothing) and `roles` (verified at the front door; decides shared-session access only)


@dataclass(frozen=True)
class AccessScope:
    """What a ctx may see in a store, in store-neutral terms: the output of `Policy.lower` and the one thing a store is handed to
    isolate tenants. The store MUST apply it INSIDE the query as a pre-filter (the Qdrant adapter turns it into one,
    `app/adapters/outbound/qdrant/qdrant_store.py::scope_filter`), never as a Python post-filter over an unscoped result.

    `tenant` is always set. `owner` narrows a memory to the person who wrote it. `created_after` is the retention cutoff for memories,
    enforced at read time: a record with no creation time does not satisfy it, so it is invisible rather than visible forever."""

    tenant: str
    kind: Literal["document", "memory", "fact"]  # "fact": a knowledge page's fact (specs/039), which no document search returns
    owner: str | None = None
    created_after: datetime | None = None
    # Which domains' documents this scope may see (docs/ACCESS_PATTERNS.md 171): a document point carries a `domains` list, and `None` here means no narrowing by domain (the
    # tenant-wide scope `Policy.lower` gives, and every memory). A tuple narrows to the documents that list one of these domains and, with `include_untagged`, to those that list none.
    domains: tuple[str, ...] | None = None
    include_untagged: bool = True

    def __post_init__(self) -> None:
        if self.domains is None:
            return
        if self.kind != "document":
            raise ValueError("only a document is tagged with domains; a memory belongs to its owner")
        if not self.domains and not self.include_untagged:
            # An empty `should` in Qdrant matches everything, so a scope that may see nothing must be refused here, never lowered to a filter that sees all.
            raise ValueError("a scope with no domain and no untagged documents sees nothing; refuse it instead of lowering it")


class Policy(Protocol):
    """The access model. PURE — no I/O, no clock, no randomness — so it's
    exhaustively testable and can't fail open on a network blip (a Policy
    that calls out to a DB to decide could itself become the outage that
    accidentally allows or denies everything)."""

    def permit(self, action: str, ctx: SecurityCtx) -> bool:
        """May this action happen at all, for this ctx? Unknown actions and
        malformed ctx (missing/empty tenant or principal) MUST return
        False — fail closed, not fail open."""
        ...

    def lower(self, ctx: SecurityCtx, target: str) -> AccessScope:
        """Lower ctx into the scope of `target` ("documents" | "memories", sharing one
        collection). The store MUST apply it INSIDE the query as a pre-filter
        (app/adapters/outbound/qdrant/qdrant_store.py) — post-filtering in Python is a correctness bug even
        if the output looks identical, since the store already returned rows this
        principal may not see."""
        ...


_KNOWN_ACTIONS = frozenset(
    {"search", "write_note", "recall_memory", "write_memory", "query_structured_data"}
)
_TARGETS = frozenset({"documents", "memories", "facts"})


class TenantIsolationPolicy:
    """The one Policy this app ships: every principal belongs to exactly one
    tenant, invisible to every other tenant. Within a tenant,
    `target="documents"` stays tenant-wide, but `target="memories"`
    additionally scopes to `ctx["principal"]` — a memory belongs to whoever
    wrote it, a second isolation axis nested inside the first."""

    def permit(self, action: str, ctx: SecurityCtx) -> bool:
        if action not in _KNOWN_ACTIONS:
            return False
        # Missing `ctx` must deny, not raise — a Policy that crashes on bad
        # input isn't "failing closed," it hands the caller an exception to
        # accidentally mishandle into failing open.
        return valid_ctx(ctx)

    def lower(self, ctx: SecurityCtx, target: str) -> AccessScope:
        if target not in _TARGETS:
            raise ValueError(f"unknown lowering target: {target!r}")
        if target == "documents":
            return AccessScope(tenant=ctx["tenant"], kind="document")
        if target == "facts":
            return AccessScope(tenant=ctx["tenant"], kind="fact")
        # Retention enforced AT RECALL TIME, not just by a background sweep (app/adapters/outbound/qdrant/memory.py::delete_memories, pattern 33) — a
        # memory past MEMORY_RETENTION_DAYS is invisible on the next read even if unswept. A memory with no `created_at` (written before
        # the field existed) does not satisfy the cutoff either: invisible until re-written, not just a future-only guarantee.
        return AccessScope(
            tenant=ctx["tenant"],
            kind="memory",
            owner=ctx["principal"],
            created_after=datetime.now(UTC) - timedelta(days=MEMORY_RETENTION_DAYS),
        )


DEFAULT_POLICY: Policy = TenantIsolationPolicy()


def valid_ctx(ctx: SecurityCtx | None) -> TypeGuard[SecurityCtx]:
    """True if `ctx` is present with a non-empty tenant and principal — the
    one check every fail-closed call site needs first. Not a Policy method:
    a structural presence check independent of which Policy is wired in.

    Typed as `TypeGuard` (not plain `bool`) so every `if valid_ctx(ctx):`
    guard also narrows `ctx` from `SecurityCtx | None` to `SecurityCtx` for
    the type checker.
    """
    if ctx is None:
        return False
    return bool(ctx.get("tenant")) and bool(ctx.get("principal"))


DISPLAY_NAME_MAX_CHARS = 100  # the authorization server's own limit for one
_ONE_SPACE = frozenset("\t\n\v\f\r\x85")


def clean_display_name(raw: object) -> str:
    """A person's display name as one line of plain text, or "" when there is none to show. The same rule the front door applies where it reads the name,
    applied again here because this text ends up in front of other people (a Slack channel) and the API does not take the door's word for what it may print: every kind of
    whitespace (a newline would let a name start a second line of a notice) becomes one space, control and invisible format characters (a right-to-left override, a
    zero-width joiner) are dropped, and a long name is cut, not refused. Anything that is not text is "". Never raises."""
    if not isinstance(raw, str):
        return ""
    out: list[str] = []
    pending_space = False
    for char in raw:
        category = unicodedata.category(char)
        if char == " " or char in _ONE_SPACE or category in ("Zs", "Zl", "Zp"):
            pending_space = bool(out)
        elif category in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        else:
            if pending_space:
                out.append(" ")
                pending_space = False
            out.append(char)
    return "".join(out)[:DISPLAY_NAME_MAX_CHARS].strip()


# How many roles an identity carries and how long a name may be. The front door applies the same limits (authlimit's `internal/roles`); they are applied again here
# because the API does not take the door's word for what it will compare against an operator's list.
MAX_ROLES = 32
ROLE_NAME_MAX_CHARS = 64
# A letter or digit, then letters, digits and . _ : - ; plain ASCII on purpose: a role is compared character for character with the operator's list, so a look-alike
# letter must never match. `fullmatch`, because `$` would let a trailing newline through.
_ROLE_NAME = re.compile(rf"[A-Za-z0-9][A-Za-z0-9._:-]{{0,{ROLE_NAME_MAX_CHARS - 1}}}")


def clean_role_names(raw: object) -> tuple[str, ...]:
    """The role names of an identity's `roles` claim: only text that is a plain word, once each, in order, at most `MAX_ROLES`. Anything else (not a list, a
    name that is not text or not a plain word) is dropped, never repaired, and never raises: a person with no roles may do nothing extra (fail closed)."""
    if not isinstance(raw, (list, tuple)):
        return ()
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and _ROLE_NAME.fullmatch(item) and item not in out:
            out.append(item)
            if len(out) == MAX_ROLES:
                break
    return tuple(out)


def roles_of(ctx: SecurityCtx | None) -> frozenset[str]:
    """The roles the front door verified for this caller (empty for header mode, a registered platform's user, or a token that names none)."""
    if ctx is None:
        return frozenset()
    claims = ctx.get("claims")
    return frozenset(clean_role_names(claims.get("roles"))) if isinstance(claims, dict) else frozenset()


AUTHOR_ID_CHARS = 8


def author_label(ctx: SecurityCtx) -> str:
    """How a user message is attributed in a conversation several people write in: the display name and the first characters of the id (`Priya Natarajan (2b34e858)`), or the
    id's start alone when the token carried no name. A name is text a person typed into their profile, so it is cleaned (`clean_display_name`); the id keeps two people who
    share a name apart."""
    claims = ctx.get("claims")
    name = clean_display_name(claims.get("name")) if isinstance(claims, dict) else ""
    short = ctx["principal"][:AUTHOR_ID_CHARS]
    return f"{name} ({short})" if name else short
