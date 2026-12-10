"""Which documents a domain may read, by the `domains` tag each document point carries (docs/ACCESS_PATTERNS.md 171).

A tenant's knowledge base is one collection. Isolation between tenants is Principle I and is applied by `Policy.lower`; this narrows it further by DOMAIN: a customer-facing
domain must not quote the staff's runbooks, and a staff domain should not wade through another team's pages. A document lists the domains it is for (`domains` on its point,
set at upload); a domain reads what lists it, and:

- a STAFF domain also reads an untagged document, so every document uploaded before the tag existed stays visible where it was, with no backfill and no outage;
- a PUBLIC domain never does. Absence of a tag means "not cleared for customers", so forgetting to tag a document leaks nothing.

The scope only narrows. It is applied to the `AccessScope` `Policy.lower` already made, so the tenant (and, for a memory, the owner) is untouched, and a domain with no scope of
its own is still its tenant's.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

from app.core.security import AccessScope


@dataclass(frozen=True)
class KnowledgeScope:
    """`domains` are the tags a document must list one of; `include_untagged` also lets in a document that lists none. Built from a manifest
    (`AgentManifest.knowledge_scope()`), so what a domain's tools read and what its prefetch reads cannot be two different things."""

    domains: tuple[str, ...]
    include_untagged: bool = True

    def __post_init__(self) -> None:
        if not self.domains and not self.include_untagged:
            raise ValueError("a knowledge scope that reads no domain and no untagged document reads nothing")
        if any(not name or name != name.strip() or "," in name for name in self.domains):
            raise ValueError(f"a domain tag is a plain name: {self.domains!r}")

    def narrow(self, scope: AccessScope) -> AccessScope:
        """`scope` limited to this domain's documents. A memory scope is returned untouched: a memory is its owner's, not a domain's."""
        if scope.kind != "document":
            return scope
        return replace(scope, domains=self.domains, include_untagged=self.include_untagged)
