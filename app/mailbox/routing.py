"""Routing, the pure half of the watcher's decision (specs/033): what a checked, classified message becomes. No I/O, no clock, no setting is read here, so every rule is a test.

The order is the safety argument:
1. `hostile` is held back first, whatever the model said: no run starts and an alert is raised. The classifier is never asked to overrule a check.
2. A message whose category has no route, or whose route goes into a domain the operator did not enable for system runs, is `unplaced`: a line in the digest, no run.
3. Otherwise the message is `ready` for a run, with its labels. The labels are computed from facts the checks and the table hold; the model contributes only `urgent` and `needs_reply`.

Autonomy is a separate, later question (`wants_autonomy`), and it can only be answered "no" more often, never "yes" more: a message the checks doubt never asks for it.
"""
import logging
from dataclasses import dataclass
from typing import Literal

from app.mailbox.checks import risk_of
from app.mailbox.classify import Verdict
from app.ports.outbound.mail import CATEGORIES, Category, MailItem, Risk

logger = logging.getLogger(__name__)

Decided = Literal["ready", "alerted", "unplaced"]

REASON_HOSTILE = "hostile"
REASON_NO_ROUTE = "no_route"
REASON_DOMAIN_NOT_ENABLED = "route_domain_not_enabled"
REASON_CLASSIFIER_FAILED = "classifier_failed"


@dataclass(frozen=True)
class Route:
    domain: str
    playbook: str


@dataclass(frozen=True)
class Decision:
    status: Decided
    risk: Risk
    flags: tuple[str, ...]
    category: Category | None
    labels: tuple[str, ...]
    route: Route | None
    reason: str | None


def parse_routes(text: str) -> dict[str, Route]:
    """`category=domain:playbook,category=domain:playbook`. An entry that does not read that way, or names a category outside the closed list, is dropped: a typo in the
    operator's table can turn a route off, never into something else."""
    table: dict[str, Route] = {}
    for entry in text.split(","):
        category, _, target = entry.strip().partition("=")
        domain, _, playbook = target.partition(":")
        category, domain, playbook = category.strip(), domain.strip(), playbook.strip()
        if category in CATEGORIES and category != "other" and domain and playbook:
            table[category] = Route(domain=domain, playbook=playbook)
        elif entry.strip():
            logger.warning("mail_route_ignored", extra={"entry_length": len(entry)})  # the entry itself is not logged: it is configuration, but never assume it is harmless
    return table


def labels_for(
    *,
    verdict: Verdict | None,
    risk: Risk,
    first_time_sender: bool,
    has_attachment: bool,
) -> tuple[str, ...]:
    """The closed-vocabulary labels of a run (`app/core/system_runs.py`), in one fixed order. `suspected_attack` is the checks' word, never the model's."""
    labels: set[str] = set()
    if risk != "clean":
        labels.add("suspected_attack")
    if first_time_sender:
        labels.add("unknown_sender")
    if has_attachment:
        labels.add("has_attachment")
    if verdict is not None and verdict.urgent:
        labels.add("urgent")
    if verdict is not None and verdict.needs_reply:
        labels.add("needs_reply")
    if not labels:
        labels.add("routine")
    return tuple(sorted(labels))  # a test holds every label here inside the API's closed vocabulary (`LABELS`): a 422 from the API must be found there, not in production


def decide(
    *,
    flags: tuple[str, ...],
    verdict: Verdict | None,
    first_time_sender: bool,
    has_attachment: bool,
    routes: dict[str, Route],
    enabled_domains: frozenset[str],
) -> Decision:
    """`verdict` is None only for a message held back before the classifier is asked (a hostile one is not sent to the model at all)."""
    risk = risk_of(flags)
    if risk == "hostile":
        return Decision("alerted", risk, flags, None, (), None, REASON_HOSTILE)
    category: Category = verdict.category if verdict is not None else "other"
    labels = labels_for(verdict=verdict, risk=risk, first_time_sender=first_time_sender, has_attachment=has_attachment)
    route = routes.get(category)
    if route is None:
        return Decision("unplaced", risk, flags, category, labels, None, REASON_NO_ROUTE)
    if route.domain not in enabled_domains:
        return Decision("unplaced", risk, flags, category, labels, None, REASON_DOMAIN_NOT_ENABLED)
    return Decision("ready", risk, flags, category, labels, route, None)


def wants_autonomy(item: MailItem, *, operator_enabled: bool) -> bool:
    """Whether the start asks for autonomous mode. Only for a message the checks found nothing in at all (no flag, not just a low score), and only when the operator turned it
    on. The API honours it only in `SYSTEM_RUN_AUTONOMOUS_DOMAINS` on top of this (constitution Principle II), so this is one of two locks, never the only one."""
    return operator_enabled and item.risk == "clean" and not item.flags and "suspected_attack" not in item.labels
