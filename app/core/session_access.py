"""Who may do what to a conversation that is not theirs (specs/031, docs/ACCESS_PATTERNS.md 140 to 142).

A conversation belongs to the person who started it, and until this module existed that was the whole rule. A team that works one mailbox together needs
more: the people who work it should see what the agent did, and some of them should be the ones who answer its approvals. This is that rule, and only that:

- ROLE-based: a person holds roles (names on the token the front door verified); the operator says which role names are readers and which are approvers.
- ATTRIBUTE-based: whether a role counts depends on the conversation (its tenant, its domain, its owner) and on the deployment (is the domain declared shared,
  may readers continue). A role never reaches across a tenant, and never into a domain the operator did not declare shared.
- DEFAULT DENY: every path that is not listed below is a refusal, and the refusal reads like "not found" at the API (the caller learns nothing).

PURE: no I/O, no clock, no randomness, so it is tested exhaustively and cannot fail open on a network blip. The caller supplies the facts (who is asking, with
which roles, who owns the conversation, in which tenant and domain); nothing here reads a request, a message, a tool argument or a model's output.

| action | owner | approver | reader | anyone else |
|---|---|---|---|---|
| read the transcript, the context, the pending approval | yes | yes | yes | no |
| send a message, compact | yes | yes | only while `readers_can_continue` | no |
| answer an approval (`resume`), cancel | yes | yes | NO | no |
| delete | yes | NO | NO | no |

An approver holds every right a reader does. A person who holds both roles is an approver. Answering an approval and cancelling are one right, because cancelling
a conversation that is paused at an approval discards what it asked for: it is a decision.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.core.config import Settings


class Action(StrEnum):
    READ = "read"
    SEND = "send"  # a new message, or compacting (which rewrites the conversation's own history)
    RESUME = "resume"  # the answer to an approval
    CANCEL = "cancel"
    DELETE = "delete"


Basis = Literal["owner", "approver", "reader", "denied"]


@dataclass(frozen=True)
class AccessRules:
    """What the operator declared. Built from the settings on every request, so a changed setting needs no restart of anything but the process that reads it."""

    domains: frozenset[str] = frozenset()
    reader_roles: frozenset[str] = frozenset()
    approver_roles: frozenset[str] = frozenset()
    readers_can_continue: bool = False

    @property
    def enabled(self) -> bool:
        """Off unless a domain AND at least one role are named: a half-written setting shares nothing."""
        return bool(self.domains) and bool(self.reader_roles or self.approver_roles)

    def shares(self, domain: str) -> bool:
        return self.enabled and domain in self.domains

    @classmethod
    def from_settings(cls, s: Settings) -> AccessRules:
        def names(raw: str) -> frozenset[str]:
            return frozenset(part.strip() for part in raw.split(",") if part.strip())

        return cls(
            domains=names(s.shared_session_domains),
            reader_roles=names(s.shared_session_reader_roles),
            approver_roles=names(s.shared_session_approver_roles),
            readers_can_continue=s.shared_session_readers_can_continue,
        )


@dataclass(frozen=True)
class Decision:
    allowed: bool
    basis: Basis
    reason: str  # a short word from a closed set; it goes in a metric label and a log line, never a claim's value


def allow(basis: Basis, reason: str) -> Decision:
    return Decision(allowed=True, basis=basis, reason=reason)


def deny(reason: str) -> Decision:
    return Decision(allowed=False, basis="denied", reason=reason)


_APPROVER_MAY = frozenset({Action.READ, Action.SEND, Action.RESUME, Action.CANCEL})


def decide(
    action: Action,
    *,
    caller_tenant: str,
    caller_principal: str,
    caller_roles: frozenset[str],
    owner_tenant: str,
    owner_principal: str,
    domain: str,
    rules: AccessRules,
) -> Decision:
    """May `caller` do `action` to the conversation `owner_principal` started in `domain`? Malformed input (an empty id) is a refusal."""
    if not (caller_tenant and caller_principal and owner_tenant and owner_principal):
        return deny("malformed")
    if caller_tenant != owner_tenant:
        return deny("tenant")
    if caller_principal == owner_principal:
        return allow("owner", "owner")
    if not rules.shares(domain):
        return deny("not_shared")
    if action is Action.DELETE:
        return deny("owner_only")
    if caller_roles & rules.approver_roles:
        return allow("approver", "role") if action in _APPROVER_MAY else deny("owner_only")
    if caller_roles & rules.reader_roles:
        if action is Action.READ or (action is Action.SEND and rules.readers_can_continue):
            return allow("reader", "role")
        return deny("reader_cannot")
    return deny("no_role")
