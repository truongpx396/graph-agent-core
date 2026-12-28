"""Who may do what to a conversation that is not theirs (specs/031, docs/ACCESS_PATTERNS.md 140 to 142).

A conversation belongs to the person who started it, and until this module existed that was the whole rule. A team that works one mailbox together needs
more: the people who work it should see what the agent did, and some of them should be the ones who answer its approvals. This is that rule, and only that:

- ROLE-based: a person holds roles (names on the token the front door verified); the operator says which role names are readers and which are approvers, for every
  shared domain or for one (`inbox=mail-approver`: each team answers for its own domain).
- ATTRIBUTE-based: whether a role counts depends on the conversation (its tenant, its domain, its owner, and whether it was created as the team's by a system run)
  and on the deployment (is the domain declared shared as a whole, may system runs start in it, may readers continue). A role never reaches across a tenant, never
  into a domain the operator did not declare shared, and never into a person's own conversation in a domain that is shared only for the team's own.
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

One thing narrows `resume` further (`may_answer`, specs/038 US7): a pause on a call that would act through somebody's personal account is that person's to approve or
reject. Cancelling it stays with the table above: it runs nothing, and without it a conversation whose account owner is away could not be continued by anyone.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from app.core.config import Settings


class Action(StrEnum):
    READ = "read"
    SEND = "send"  # a new message, or compacting (which rewrites the conversation's own history)
    RESUME = "resume"  # the answer to an approval
    CANCEL = "cancel"
    DELETE = "delete"


Basis = Literal["owner", "approver", "reader", "denied"]
Standing = Literal["approver", "reader", "none"]


def split_names(raw: str) -> frozenset[str]:
    """A comma-separated setting as a set of names: blanks dropped, nothing else interpreted."""
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def _roles_by_domain(raw: str) -> tuple[frozenset[str], dict[str, frozenset[str]]]:
    """`a,b` names roles for every shared domain; `inbox=a|b` names them for one. Comma between entries, `|` between the roles of one domain (a role name never holds
    either, or an `=`). An entry that names a domain and no role, or a role and no domain, grants nothing: a half-written setting fails closed."""
    everywhere: set[str] = set()
    per_domain: dict[str, set[str]] = {}
    for entry in (part.strip() for part in raw.split(",")):
        if not entry:
            continue
        if "=" not in entry:
            everywhere.add(entry)
            continue
        domain, _, roles = entry.partition("=")
        named = {role.strip() for role in roles.split("|") if role.strip()}
        if domain.strip() and named:
            per_domain.setdefault(domain.strip(), set()).update(named)
    return frozenset(everywhere), {domain: frozenset(named) for domain, named in per_domain.items()}


@dataclass(frozen=True)
class AccessRules:
    """What the operator declared. Built from the settings on every request, so a changed setting needs no restart of anything but the process that reads it."""

    domains: frozenset[str] = frozenset()  # every conversation in these is the team's
    flagged_domains: frozenset[str] = frozenset()  # in these only the conversations created as the team's (system runs, specs/032); a person's own stay private
    reader_roles: frozenset[str] = frozenset()  # readers in every shared domain
    approver_roles: frozenset[str] = frozenset()  # approvers in every shared domain
    domain_reader_roles: Mapping[str, frozenset[str]] = field(default_factory=dict)  # readers in one domain
    domain_approver_roles: Mapping[str, frozenset[str]] = field(default_factory=dict)  # approvers in one domain
    readers_can_continue: bool = False

    def readers_of(self, domain: str) -> frozenset[str]:
        return self.reader_roles | self.domain_reader_roles.get(domain, frozenset())

    def approvers_of(self, domain: str) -> frozenset[str]:
        return self.approver_roles | self.domain_approver_roles.get(domain, frozenset())

    def has_roles(self, domain: str) -> bool:
        return bool(self.readers_of(domain) or self.approvers_of(domain))

    @property
    def enabled(self) -> bool:
        """Off unless a domain (shared as a whole, or one system runs start in) AND at least one role are named: a half-written setting shares nothing."""
        named = any((self.reader_roles, self.approver_roles, *self.domain_reader_roles.values(), *self.domain_approver_roles.values()))
        return named and bool(self.domains or self.flagged_domains)

    def shares(self, domain: str) -> bool:
        """The domain is shared AS A WHOLE: listed AND some role is named for it. A listed domain nobody may open is not shared."""
        return self.enabled and domain in self.domains and self.has_roles(domain)

    def may_share(self, domain: str) -> bool:
        """Some conversation in this domain may be the team's: it is shared as a whole, or system runs start in it, and a role is named for it. What a turn there
        writes (whose row it marks, who wrote a message) follows this, not the conversation: a person's own turn reaches only a conversation they were let into."""
        return self.enabled and (domain in self.domains or domain in self.flagged_domains) and self.has_roles(domain)

    def opens(self, domain: str, *, conversation_shared: bool) -> bool:
        """May a role open THIS conversation: its domain is shared as a whole, or it was created as the team's in a domain system runs start in."""
        return self.shares(domain) or (conversation_shared and self.may_share(domain))

    def standing(self, domain: str, roles: frozenset[str]) -> Standing:
        """What `roles` make a person in `domain`: an approver (also when they hold both kinds), a reader, or nothing."""
        if roles & self.approvers_of(domain):
            return "approver"
        if roles & self.readers_of(domain):
            return "reader"
        return "none"

    @classmethod
    def from_settings(cls, s: Settings) -> AccessRules:
        readers, readers_by_domain = _roles_by_domain(s.shared_session_reader_roles)
        approvers, approvers_by_domain = _roles_by_domain(s.shared_session_approver_roles)
        return cls(
            domains=split_names(s.shared_session_domains),
            flagged_domains=split_names(s.system_run_domains),
            reader_roles=readers,
            approver_roles=approvers,
            domain_reader_roles=readers_by_domain,
            domain_approver_roles=approvers_by_domain,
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


def may_answer(caller_principal: str, approvable_by: Mapping[str, object] | None) -> bool:
    """May this person approve or reject a pause that says whose answer it needs (specs/038 US7, docs/ACCESS_PATTERNS.md 205)? A call that acts through
    somebody's personal account is that person's to decide, whatever roles anyone else holds. Asked AFTER `decide` allowed `RESUME`, so it only ever takes
    an approver away. None names nobody: the roles above are the whole answer."""
    return approvable_by is None or (bool(caller_principal) and approvable_by.get("principal") == caller_principal)


def told_to(caller_principal: str, pause: dict[str, Any]) -> dict[str, Any]:
    """A pause (or any event) as this caller is told it: whose answer it needs becomes whether that is THEM. The person's id stays inside, and no client has to
    know its own id to decide what to draw. Anything that names nobody is returned as it is."""
    needs = pause.get("approvable_by")
    return {**pause, "approvable_by": {"accounts": needs["accounts"], "you": may_answer(caller_principal, needs)}} if needs else pause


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
    conversation_shared: bool = False,
) -> Decision:
    """May `caller` do `action` to the conversation `owner_principal` started in `domain`? `conversation_shared` is true for one created as the team's. Malformed
    input (an empty id) is a refusal."""
    if not (caller_tenant and caller_principal and owner_tenant and owner_principal):
        return deny("malformed")
    if caller_tenant != owner_tenant:
        return deny("tenant")
    if caller_principal == owner_principal:
        return allow("owner", "owner")
    if not rules.opens(domain, conversation_shared=conversation_shared):
        return deny("not_shared")
    if action is Action.DELETE:
        return deny("owner_only")
    standing = rules.standing(domain, caller_roles)
    if standing == "approver":
        return allow("approver", "role") if action in _APPROVER_MAY else deny("owner_only")
    if standing == "reader":
        if action is Action.READ or (action is Action.SEND and rules.readers_can_continue):
            return allow("reader", "role")
        return deny("reader_cannot")
    return deny("no_role")
