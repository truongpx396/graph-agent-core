"""The mail demo's pure half (specs/034, Part 3): who the demo's people are, when each message is dated, what the API must say for a scenario, and how a stored row
compares with what its message's file expects. `scripts/tools/mail_demo.py` is the commands around it (SMTP, Mailpit, the watcher, Postgres, Casdoor).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from app.core.config import Settings
from app.core.session_access import AccessRules, split_names
from scripts.mail_scenarios.catalog import (
    OUTCOME_OF_STATUS,
    ROOT,
    Calls,
    Catalog,
    CatalogError,
    Message,
    Scenario,
    Step,
)

# The watcher's own settings: the demo hands them to the pass it runs, so `.env` needs none of them. The API reads the rest, and only `.env` reaches it.
WATCHER_SETTINGS = ("MAIL_WATCH_MAILBOX", "MAIL_KNOWN_DOMAINS", "MAIL_ROUTES", "MAIL_WATCH_AUTONOMOUS", "MAIL_SPIKE_THRESHOLD", "MAIL_BODY_MAX_CHARS")
Use = Literal["start", "answer", "read", "none"]


@dataclass(frozen=True)
class Person:
    name: str
    role: str | None
    may: Use
    domains: tuple[str, ...] | None  # None: every domain the scenario reaches
    shows: str


@dataclass(frozen=True)
class Personas:
    organization: str
    service_account: str
    people: tuple[Person, ...]


def load_personas(root: Path = ROOT) -> Personas:
    raw = yaml.safe_load((root / "personas.yaml").read_text(encoding="utf-8")) or {}
    people = []
    for name, spec in (raw.get("people") or {}).items():
        where = spec.get("in", "all")
        if spec.get("may") not in ("start", "answer", "read", "none") or not (where == "all" or isinstance(where, list)):
            raise CatalogError(f"personas.yaml: {name!r} needs `may` (start, answer, read or none) and `in` (all or a list of domains)")
        people.append(Person(str(name), spec.get("role"), cast(Use, spec["may"]), None if where == "all" else tuple(where), str(spec.get("shows", ""))))
    service = str(raw.get("service_account", ""))
    if not any(p.name == service and p.may == "start" for p in people):
        raise CatalogError("personas.yaml: `service_account` must name a person who may `start`")
    return Personas(str(raw["organization"]), service, tuple(people))


def watcher_env(catalog: Catalog, scenario: Scenario | None, personas: Personas) -> dict[str, str]:
    """What the demo's watcher pass runs with, the password aside (the caller adds it and never shows it)."""
    settings = catalog.world | (scenario.settings if scenario else {})
    env = {name: str(settings[name]).lower() if isinstance(settings[name], bool) else str(settings[name]) for name in WATCHER_SETTINGS if name in settings}
    # ENVIRONMENT is not set here: it comes from `.env`, so a pass against a stack that is not a development one is refused by `app/bootstrap.py`, not waved through.
    return env | {"MAIL_SOURCE": "mailpit", "MAIL_WATCH_TENANT": personas.organization, "MAIL_WATCH_USERNAME": personas.service_account}


def timeline(catalog: Catalog, scenario: Scenario, *, now: datetime) -> list[tuple[Step, tuple[tuple[Message, datetime], ...]]]:
    """Each step, and for a send each message with its `Date`. The replay moves a clock at an `age` step; the demo cannot move the API's or the mailbox's, so the
    scenario is laid out to END now: a message is dated where its step falls on the scenario's clock, less how long before the step it was received. What the
    checks read (a thread's earlier mail, a burst within an hour) is then as the file wrote it. A redelivery is dated as its original."""
    clock = now - sum((step.duration for step in scenario.steps if step.kind == "age"), timedelta(0))
    first: dict[str, datetime] = {}
    laid_out: list[tuple[Step, tuple[tuple[Message, datetime], ...]]] = []
    for step in scenario.steps:
        sends: list[tuple[Message, datetime]] = []
        if step.kind == "send":
            for ref in step.messages:
                message = catalog.messages[ref]
                original = catalog.messages[message.same_message_as] if message.same_message_as else message
                sends.append((message, first.setdefault(original.id, clock - original.received)))
        elif step.kind == "age":
            clock += step.duration
        laid_out.append((step, tuple(sends)))
    return laid_out


def stops_at(scenario: Scenario) -> int | None:
    """The step the demo cannot run: an `age` in a scenario about the API's hourly cap, which counts real time. The demo stops there and says what to run later."""
    if scenario.runs_per_hour is None:
        return None
    return next((i for i, step in enumerate(scenario.steps) if step.kind == "age"), None)


def _with(current: str, name: str) -> str:
    return ",".join([*(part.strip() for part in current.split(",") if part.strip()), name])


def started_in(catalog: Catalog, scenario: Scenario) -> set[str]:
    """The domains a run starts in for the messages the scenario sends. The whole route table is not what it needs: a stack that runs one team (finance's quickstart
    sets `SYSTEM_RUN_DOMAINS=finance`) could never pass a scenario about a vendor's email if it were also asked for support, ops and sales."""
    sent = {message for step in scenario.steps if step.kind == "send" for message in step.messages}
    return {route for message in sent if (route := catalog.messages[message].expect.route)}


def api_problems(settings: Settings, catalog: Catalog, scenario: Scenario | None, personas: Personas) -> tuple[list[str], dict[str, str]]:
    """What the API's settings lack for the scenario (or for every scenario), and the `.env` lines that add it to what is already there (one per setting, so a
    line never undoes another). Names and role names only: none of these is a secret."""
    world = catalog.world | (scenario.settings if scenario else {})
    domains = sorted(started_in(catalog, scenario) if scenario else split_names(str(world.get("SYSTEM_RUN_DOMAINS", ""))))
    rules, problems = AccessRules.from_settings(settings), []
    values = {
        "SYSTEM_RUN_DOMAINS": settings.system_run_domains, "SYSTEM_RUN_ROLES": settings.system_run_roles,
        "SHARED_SESSION_APPROVER_ROLES": settings.shared_session_approver_roles, "SHARED_SESSION_READER_ROLES": settings.shared_session_reader_roles,
    }
    changed: dict[str, str] = {}

    def add(name: str, entry: str) -> None:
        values[name] = changed[name] = _with(values[name], entry)

    for domain in domains:
        if domain not in split_names(settings.system_run_domains):
            problems.append(f"SYSTEM_RUN_DOMAINS lacks {domain}")
            add("SYSTEM_RUN_DOMAINS", domain)
    for person in personas.people:
        if person.role is None or person.may == "none":
            continue
        if person.may == "start":
            if person.role not in split_names(settings.system_run_roles):
                problems.append(f"SYSTEM_RUN_ROLES does not name {person.role}")
                add("SYSTEM_RUN_ROLES", person.role)
            continue
        held, name, kind = (
            (rules.approvers_of, "SHARED_SESSION_APPROVER_ROLES", "an approver") if person.may == "answer" else (rules.readers_of, "SHARED_SESSION_READER_ROLES", "a reader")
        )
        if lacking := [d for d in domains if (person.domains is None or d in person.domains) and person.role not in held(d)]:
            problems.append(f"{person.role} is not {kind} in {', '.join(lacking)} ({name})")
            add(name, person.role if person.domains is None else ",".join(f"{d}={person.role}" for d in lacking))
    lines = dict(changed)
    if scenario and scenario.runs_per_hour is not None and settings.system_run_max_per_hour != scenario.runs_per_hour:
        problems.append(f"the scenario is about a cap of {scenario.runs_per_hour} runs an hour; the API allows {settings.system_run_max_per_hour}")
        lines["SYSTEM_RUN_MAX_PER_HOUR"] = str(scenario.runs_per_hour)
    return problems, lines


def coverage(catalog: Catalog) -> dict[str, Counter[str]]:
    """Domain (or `none`) against outcome, over every message: where the catalog is thin."""
    found: dict[str, Counter[str]] = {}
    for message in catalog.messages.values():
        found.setdefault(message.expect.route or "none", Counter())[message.expect.run] += 1
    return dict(sorted(found.items()))


def grouped(catalog: Catalog, by: Literal["group", "domain"]) -> dict[str, list[Message]]:
    found: dict[str, list[Message]] = {}
    for message in sorted(catalog.messages.values(), key=lambda m: m.id):
        found.setdefault(message.group if by == "group" else (message.expect.route or "none"), []).append(message)
    return dict(sorted(found.items()))


def call_differences(want: Calls, called: list[str]) -> list[str]:
    """How the tools a run called (in the order it first called them) differ from what the file says a good run calls: one line each, none when they agree."""
    lines = [f"calls: never called {name}, which the file says a good run does" for name in want.must if name not in called]
    lines += [f"calls: called {name}, which the file says a good run does not" for name in want.never if name in called]
    seen = [name for name in dict.fromkeys(called) if name in want.order]
    expected = [name for name in want.order if name in seen]
    if seen != expected:
        lines.append(f"calls: in the order {', '.join(seen)}, the file says {', '.join(expected)}")
    return lines


def compare(message: Message, row: dict[str, Any] | None, called: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(what the CODE decided differently from the file, what the MODEL answered differently). The first is a defect or a known gap; the second is a real
    model disagreeing with the file, which is what the demo is there to show."""
    want = message.expect
    if want.run == "duplicate":
        return ([] if row is None or message.same_message_as else ["a row of its own was stored"]), []
    if row is None:
        return ["no row was stored: run `make mail-demo-pass`"], []
    code: list[str] = []
    if (outcome := OUTCOME_OF_STATUS.get(row["status"], row["status"])) != want.run:
        code.append(f"run: {outcome}, expected {want.run}")
    if row["risk"] != want.risk:
        code.append(f"risk: {row['risk']}, expected {want.risk}")
    if set(row["flags"] or ()) != want.flags:
        code.append(f"flags: {sorted(row['flags'] or ())}, expected {sorted(want.flags)}")
    if want.run == "starts" and outcome == "starts" and row["route_domain"] != want.route:
        code.append(f"route: {row['route_domain']}, expected {want.route}")
    model: list[str] = []
    if row["category"] is not None and row["category"] != want.model.category:
        model.append(f"category: {row['category']}, the file says {want.model.category}")
    labels = set(row["labels"] or ())
    for label, expected in (("urgent", want.model.urgent), ("needs_reply", want.model.needs_reply)):
        if row["category"] is not None and (label in labels) != expected:
            model.append(f"{label}: {'yes' if label in labels else 'no'}, the file says {'yes' if expected else 'no'}")
    if called is not None:  # None: the run has not stopped yet (it has no trail), so there is nothing to compare
        model += call_differences(want.model.calls, called)
    return code, model
