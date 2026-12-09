"""Who is told that something happened in a conversation: the channels a hint is published to, and the channels a person listens on (specs/035, docs/RUNTIME_PATTERNS.md 168).

A page that is told "a turn started in thread X" must be told only if it could read thread X anyway: tenant isolation (constitution Principle I) is not something a
notification may relax. Checking each reader against each hint would be one lookup per reader per event, so the answer is worked out from both ends and meets in a
channel name:

- a hint about a conversation goes to the channel of its OWNER, and, when the conversation is open to the team (`AccessRules.opens`), to the channel of its DOMAIN;
- a person listens on their own channel, and on the channel of every domain where their verified roles make them a reader or an approver (`AccessRules.standing`).

That is `session_access.decide(READ)` split in two, and `tests/core/test_hint_audience.py` holds that they agree on every combination: a hint reaches a person exactly
when they may read the conversation. A hint carries ids and a kind only (never a title, a message or a tool's argument), and the page asks the API, as itself, what
it wants to know, so the API's own check stands behind this one.

PURE, like `session_access.py`: no I/O, no clock. A channel name is a digest of the tenant and the person (or the domain), so a tenant or a person whose id holds a
separator cannot name another's channel, and no personal id is written to the broker.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Collection

from app.core.session_access import AccessRules

_PREFIX = "agent:hints:"


def person_channel(tenant: str, principal: str) -> str:
    """The channel of one person's own conversations, in every domain."""
    return _PREFIX + hashlib.sha256(json.dumps(["person", tenant, principal]).encode()).hexdigest()


def domain_channel(tenant: str, domain: str) -> str:
    """The channel of the people who may read the team's conversations in one domain. Never a tenant-wide channel: a domain is where the operator's roles apply."""
    return _PREFIX + hashlib.sha256(json.dumps(["domain", tenant, domain]).encode()).hexdigest()


def publish_channels(rules: AccessRules, *, tenant: str, domain: str, owner: str, conversation_shared: bool) -> list[str]:
    """Where a hint about this conversation goes. Empty only for a malformed id: a conversation always has its owner."""
    if not (tenant and domain and owner):
        return []
    channels = [person_channel(tenant, owner)]
    if rules.opens(domain, conversation_shared=conversation_shared):
        channels.append(domain_channel(tenant, domain))
    return channels


def listen_channels(rules: AccessRules, *, tenant: str, principal: str, roles: frozenset[str], candidate_domains: Collection[str]) -> list[str]:
    """What a person listens on: their own channel and each domain where they hold a role. `candidate_domains` is every domain the operator named for sharing (the
    caller reads it from the same settings `rules` was built from): a domain outside it has no team conversations, so nothing is published there."""
    if not (tenant and principal):
        return []
    channels = [person_channel(tenant, principal)]
    channels += [domain_channel(tenant, d) for d in sorted(candidate_domains) if d and rules.may_share(d) and rules.standing(d, roles) != "none"]
    return channels


def candidate_domains(rules: AccessRules) -> frozenset[str]:
    """The domains where some conversation may be the team's: shared as a whole, or one system runs start in."""
    return rules.domains | rules.flagged_domains
