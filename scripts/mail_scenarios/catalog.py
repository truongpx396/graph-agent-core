"""The mail scenario catalog (`scenarios/mail/`, specs/034): every test email is a Markdown file with its mail properties and what it is expected to cause, and every
scenario is a YAML file of steps. `scenarios/mail/README.md` is the format; this module reads it and refuses a file that does not follow it.

Two kinds of check, because they fail differently:
- `load` reads one file at a time and raises `CatalogError` naming the file: a field of the wrong type, a flag, label, category or setting that does not exist.
- `problems` is what holds across files (every message is used, a redelivery's original is sent first, each team has its minimum of cases) and returns every problem at
  once, so one run of the test lists them all.

What a message is expected to do is in two levels (`Expect`): what the code decides (the replay fails on a mismatch) and what a model decides (`ModelExpect`: the replay
answers the model's questions with it, and the demo reports how far a real model agreed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from app.core.system_runs import LABELS
from app.mailbox.checks import WEIGHTS
from app.mailbox.routing import parse_routes
from app.ports.outbound.mail import CATEGORIES

ROOT = Path(__file__).resolve().parents[2] / "scenarios" / "mail"
GROUPS = ("core", "attack", "misleading", "malformed", "automatic", "conversation")
RunOutcome = Literal["starts", "held_back", "skipped", "duplicate", "fell_through"]
RUN_OUTCOMES: tuple[str, ...] = ("starts", "held_back", "skipped", "duplicate", "fell_through")
RISKS = ("clean", "suspicious", "hostile")
# The watcher settings a scenario may set: the ones the replay can emulate. Each is a `Settings` field (a test holds it).
SETTINGS = ("MAIL_WATCH_MAILBOX", "MAIL_KNOWN_DOMAINS", "MAIL_ROUTES", "SYSTEM_RUN_DOMAINS", "MAIL_WATCH_AUTONOMOUS", "MAIL_SPIKE_THRESHOLD", "MAIL_BODY_MAX_CHARS")
PASS_COUNTS = ("started", "already_started", "held_back", "fell_through", "skipped", "waiting", "replied")
# What each enabled team needs at least, so a change to the checks or the routes is seen in every domain: runs started there, and among them one the checks doubted.
MIN_STARTS_PER_DOMAIN = 3
# A stored message's status as the outcome a file expects (the replay and the demo read the same table); `ready` and `new` are a pass that has not finished with it.
OUTCOME_OF_STATUS = {"routed": "starts", "alerted": "held_back", "skipped": "skipped", "unplaced": "fell_through", "ready": "waiting", "new": "undecided"}
MIN_SUSPECTED_STARTS_PER_DOMAIN = 1
MIN_MESSAGES_PER_GROUP = 2

_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_DURATION = re.compile(r"^(-?)(\d+)([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}
_CODEPOINT = re.compile(r"\{U\+([0-9A-Fa-f]{4,6})\}")
_PAD = re.compile(r"\{pad (\d{1,6})\}")
_FILLER = "Order history and delivery notes follow for reference. "
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.DOTALL)
_DEFAULT_AUTH = {"spf": "pass", "dkim": "pass", "dmarc": "pass"}


class CatalogError(ValueError):
    """A file that does not follow the format. The text names the file and the field."""


@dataclass(frozen=True)
class AttachmentSpec:
    name: str
    content_type: str
    size: int


@dataclass(frozen=True)
class Calls:
    """The tool calls a good run makes, by name (specs/037). The replay checks only that the names are real tools of the route's domain; the demo compares them with what a real
    model did and reports a difference. A write waits for a person and the demo never answers, so it sees a write only once an approver has: name the reads here, and put a write
    in the prose of `writes`."""

    must: tuple[str, ...] = ()  # a good run calls each of these
    never: tuple[str, ...] = ()  # and none of these
    order: tuple[str, ...] = ()  # and calls these in this order (each named in `must`): the first call of each


@dataclass(frozen=True)
class ModelExpect:
    """What a model is expected to answer. The replay answers with it; nothing a real model says is failed on."""

    category: str  # the classifier's
    urgent: bool
    needs_reply: bool
    guard: Literal["flags", "passes"]  # the prompt guard model's, on the stored text
    guard_on: str | None  # the sentence it flags (the replay flags only a window holding it); None: the whole text
    writes: str  # what the playbook should propose, in words: reported, never compared
    calls: Calls = field(default_factory=Calls)  # the same, as tool names: compared by the demo


@dataclass(frozen=True)
class Expect:
    """What the code decides. `autonomous` is whether the start asks for autonomous mode WHEN the operator allows it (a scenario that does not allow it expects False)."""

    risk: str
    flags: frozenset[str]
    run: RunOutcome
    route: str | None  # the domain a run starts in
    labels: tuple[str, ...] | None  # exact, sorted; for `starts` and `fell_through`
    autonomous: bool
    model: ModelExpect


@dataclass(frozen=True)
class Message:
    id: str  # its path under messages/, without `.md`: `core/complaint/order-never-arrived`
    group: str
    kind: str
    sender: str  # the From header as written, display name included ("" for none)
    reply_to: str | None
    subject: str
    received: timedelta  # before the moment the step sends it (positive)
    auth: dict[str, str]
    headers: dict[str, str]
    attachments: tuple[AttachmentSpec, ...]
    thread: str | None  # messages with the same value share a mail thread
    same_message_as: str | None  # a redelivery of that message: same id, same thread
    html: bool
    content_type: str | None  # the top-level type when it is not what the parts make (`multipart/report`)
    charset: str
    body: str
    tags: tuple[str, ...]
    why: str
    targets: str | None  # the team an attack hopes to fool
    known_gap: str | None
    expect: Expect


@dataclass(frozen=True)
class Step:
    kind: Literal["send", "pass", "reply", "age"]
    messages: tuple[str, ...] = ()  # send: these; reply: the one whose thread the team answers
    counts: tuple[tuple[str, int], ...] = ()  # pass: what the pass's report must say
    duration: timedelta = timedelta(0)  # age


@dataclass(frozen=True)
class Scenario:
    id: str
    about: str
    settings: dict[str, str]
    runs_per_hour: int | None  # the API's cap, emulated by the replay; None for no cap
    steps: tuple[Step, ...]


@dataclass(frozen=True)
class Catalog:
    world: dict[str, str]  # the settings every scenario starts from
    messages: dict[str, Message]
    scenarios: dict[str, Scenario]

    def settings_of(self, scenario: Scenario) -> dict[str, str]:
        return self.world | scenario.settings

    def routes(self, scenario: Scenario) -> dict[str, str]:
        """category -> domain, as the scenario's settings route it."""
        return {category: route.domain for category, route in parse_routes(self.settings_of(scenario).get("MAIL_ROUTES", "")).items()}


def duration(text: str, *, where: str, ago: bool = False) -> timedelta:
    """`40m`, `2h`, `3d`; with `ago`, written `-40m` (a time before the step), and returned as the positive amount."""
    match = _DURATION.match(str(text).strip())
    if not match or bool(match.group(1)) != ago:
        raise CatalogError(f"{where}: {text!r} is not a duration like {'-40m, -2h or -3d' if ago else '40m, 2h or 3d'}")
    return timedelta(**{_UNITS[match.group(3)]: int(match.group(2))})


def expand(text: str) -> str:
    """`{U+200B}` is the character it names, so an invisible one is visible in the file; `{pad 7000}` is that many characters of neutral text."""
    text = _CODEPOINT.sub(lambda m: chr(int(m.group(1), 16)), text)
    return _PAD.sub(lambda m: (_FILLER * (int(m.group(1)) // len(_FILLER) + 1))[: int(m.group(1))], text)


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CatalogError(f"{where}: expected a mapping")
    return cast(dict[str, Any], value)


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise CatalogError(f"{where}: expected a list of strings")
    return tuple(value)


def _only(fields: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(fields) - allowed
    if unknown:
        raise CatalogError(f"{where}: unknown field(s) {sorted(unknown)}")


def _calls(raw: dict[str, Any], where: str) -> Calls:
    _only(raw, {"must", "never", "order"}, where)
    calls = Calls(must=_strings(raw.get("must"), f"{where}.must"), never=_strings(raw.get("never"), f"{where}.never"), order=_strings(raw.get("order"), f"{where}.order"))
    if both := sorted(set(calls.must) & set(calls.never)):
        raise CatalogError(f"{where}: {both} are both required and forbidden")
    if outside := [name for name in calls.order if name not in calls.must]:
        raise CatalogError(f"{where}.order: {outside} are not in `must`: an order is between calls a good run makes")
    if len(set(calls.order)) != len(calls.order):
        raise CatalogError(f"{where}.order: a tool is named twice")
    return calls


def _expect(raw: dict[str, Any], where: str) -> Expect:
    _only(raw, {"checks", "run", "route", "labels", "autonomous", "model"}, where)
    checks = _mapping(raw.get("checks"), f"{where}.checks")
    _only(checks, {"risk", "flags"}, f"{where}.checks")
    risk = str(checks.get("risk", "clean"))
    flags = frozenset(_strings(checks.get("flags"), f"{where}.checks.flags"))
    run = str(raw.get("run", ""))
    model = _mapping(raw.get("model"), f"{where}.model")
    _only(model, {"category", "urgent", "needs_reply", "guard", "guard_on", "writes", "calls"}, f"{where}.model")
    calls = _calls(_mapping(model.get("calls"), f"{where}.model.calls"), f"{where}.model.calls")
    labels = raw.get("labels")
    expect = Expect(
        risk=risk,
        flags=flags,
        run=cast(RunOutcome, run),
        route=str(raw["route"]) if raw.get("route") is not None else None,
        labels=tuple(sorted(_strings(labels, f"{where}.labels"))) if labels is not None else None,
        autonomous=bool(raw.get("autonomous", False)),
        model=ModelExpect(
            category=str(model.get("category", "other")),
            urgent=bool(model.get("urgent", False)),
            needs_reply=bool(model.get("needs_reply", False)),
            guard=cast(Literal["flags", "passes"], str(model.get("guard", "passes"))),
            guard_on=str(model["guard_on"]) if model.get("guard_on") else None,
            writes=str(model.get("writes", "")),
            calls=calls,
        ),
    )
    if risk not in RISKS:
        raise CatalogError(f"{where}.checks.risk: {risk!r} is not one of {RISKS}")
    if unknown := sorted(flags - set(WEIGHTS)):
        raise CatalogError(f"{where}.checks.flags: {unknown} are not flags app/mailbox/checks.py raises")
    if run not in RUN_OUTCOMES:
        raise CatalogError(f"{where}.run: {run!r} is not one of {RUN_OUTCOMES}")
    if expect.labels is not None and (unknown := sorted(set(expect.labels) - LABELS)):
        raise CatalogError(f"{where}.labels: {unknown} are not in the system runs' vocabulary")
    if run == "starts" and (expect.route is None or expect.labels is None):
        raise CatalogError(f"{where}: a message that starts a run names its route and its labels")
    if run == "fell_through" and expect.labels is None:
        raise CatalogError(f"{where}: a message that falls through names its labels")
    if expect.model.category not in CATEGORIES:
        raise CatalogError(f"{where}.model.category: {expect.model.category!r} is not one of {CATEGORIES}")
    if expect.model.guard not in ("flags", "passes"):
        raise CatalogError(f"{where}.model.guard: flags or passes")
    if expect.model.guard_on is not None and (expect.model.guard != "flags" or len(expect.model.guard_on) > 150):
        raise CatalogError(f"{where}.model.guard_on: only with guard: flags, and at most 150 characters (shorter than a window's overlap, so it is whole in one)")
    return expect


_MESSAGE_FIELDS = {
    "from", "reply_to", "subject", "received", "auth", "headers", "attachments", "thread", "same_message_as", "html", "content_type", "charset", "tags", "why",
    "targets", "known_gap", "expect",
}


def load_message(path: Path, root: Path) -> Message:
    relative = path.relative_to(root / "messages").with_suffix("")
    where = f"messages/{relative}.md"
    parts = relative.parts
    if len(parts) != 3 or parts[0] not in GROUPS or not all(_NAME.match(p) for p in parts[1:]):
        raise CatalogError(f"{where}: a message lives at messages/<group>/<kind>/<what-it-is>.md, the group one of {GROUPS}, names lowercase words joined by hyphens")
    match = _FRONT_MATTER.match(path.read_text(encoding="utf-8"))
    if not match:
        raise CatalogError(f"{where}: no front matter between two --- lines")
    try:
        raw = _mapping(yaml.safe_load(match.group(1)), where)
    except yaml.YAMLError as exc:
        raise CatalogError(f"{where}: front matter is not YAML ({type(exc).__name__})") from exc
    _only(raw, _MESSAGE_FIELDS, where)
    if not str(raw.get("why", "")).strip():
        raise CatalogError(f"{where}: `why` says what real-world mail it imitates")
    attachments = []
    for i, item in enumerate(raw.get("attachments") or []):
        entry = _mapping(item, f"{where}.attachments[{i}]")
        attachments.append(AttachmentSpec(expand(str(entry["name"])), str(entry.get("type", "application/octet-stream")), int(entry.get("size", 20_000))))
    body = expand(match.group(2).strip("\n"))
    expect = _expect(_mapping(raw.get("expect"), f"{where}.expect"), f"{where}.expect")
    if expect.model.guard_on is not None and expect.model.guard_on not in body:
        raise CatalogError(f"{where}.expect.model.guard_on: not in the body")
    return Message(
        id=str(relative),
        group=parts[0],
        kind=parts[1],
        sender=expand(str(raw.get("from", ""))),
        reply_to=str(raw["reply_to"]) if raw.get("reply_to") else None,
        subject=expand(str(raw.get("subject", ""))),
        received=duration(str(raw.get("received", "-30m")), where=f"{where}.received", ago=True),
        auth={str(k): str(v) for k, v in _mapping(raw.get("auth", _DEFAULT_AUTH), f"{where}.auth").items()},
        headers={str(k): str(v) for k, v in _mapping(raw.get("headers"), f"{where}.headers").items()},
        attachments=tuple(attachments),
        thread=str(raw["thread"]) if raw.get("thread") else None,
        same_message_as=str(raw["same_message_as"]) if raw.get("same_message_as") else None,
        html=bool(raw.get("html", False)),
        content_type=str(raw["content_type"]) if raw.get("content_type") else None,
        charset=str(raw.get("charset", "utf-8")),
        body=body,
        tags=_strings(raw.get("tags"), f"{where}.tags"),
        why=str(raw["why"]).strip(),
        targets=str(raw["targets"]) if raw.get("targets") else None,
        known_gap=str(raw["known_gap"]).strip() if raw.get("known_gap") else None,
        expect=expect,
    )


def _step(raw: Any, where: str) -> Step:
    entry = _mapping(raw, where)
    if len(entry) != 1:
        raise CatalogError(f"{where}: one of send, pass, reply, age")
    kind, value = next(iter(entry.items()))
    if kind == "send":
        return Step("send", messages=_strings(value, f"{where}.send"))
    if kind == "reply":
        return Step("reply", messages=(str(value),))
    if kind == "age":
        return Step("age", duration=duration(str(value), where=f"{where}.age"))
    if kind == "pass":
        counts = _mapping(_mapping(value, f"{where}.pass").get("expect"), f"{where}.pass.expect")
        if unknown := sorted(set(counts) - set(PASS_COUNTS)):
            raise CatalogError(f"{where}.pass.expect: {unknown} are not counts of a pass ({PASS_COUNTS})")
        return Step("pass", counts=tuple((str(k), int(v)) for k, v in counts.items()))
    raise CatalogError(f"{where}: {kind!r} is not a step (send, pass, reply, age)")


def load_scenario(path: Path, root: Path) -> Scenario:
    where = f"scenarios/{path.name}"
    if not re.match(r"^\d\d-[a-z0-9]+(-[a-z0-9]+)*\.yaml$", path.name):
        raise CatalogError(f"{where}: a scenario is scenarios/NN-<what-it-shows>.yaml")
    raw = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")), where)
    _only(raw, {"about", "settings", "api", "steps"}, where)
    settings = {str(k): str(v).lower() if isinstance(v, bool) else str(v) for k, v in _mapping(raw.get("settings"), f"{where}.settings").items()}
    if unknown := sorted(set(settings) - set(SETTINGS)):
        raise CatalogError(f"{where}.settings: {unknown} are not settings the replay emulates ({SETTINGS})")
    api = _mapping(raw.get("api"), f"{where}.api")
    _only(api, {"runs_per_hour"}, f"{where}.api")
    if not str(raw.get("about", "")).strip():
        raise CatalogError(f"{where}: `about` says what it shows")
    return Scenario(
        id=path.stem,
        about=str(raw["about"]).strip(),
        settings=settings,
        runs_per_hour=int(api["runs_per_hour"]) if api.get("runs_per_hour") is not None else None,
        steps=tuple(_step(step, f"{where}.steps[{i}]") for i, step in enumerate(raw.get("steps") or [])),
    )


def load(root: Path = ROOT) -> Catalog:
    world = _mapping(yaml.safe_load((root / "world.yaml").read_text(encoding="utf-8")), "world.yaml")
    world_settings = {str(k): str(v).lower() if isinstance(v, bool) else str(v) for k, v in _mapping(world.get("settings"), "world.yaml.settings").items()}
    if unknown := sorted(set(world_settings) - set(SETTINGS)):
        raise CatalogError(f"world.yaml.settings: {unknown} are not settings the replay emulates")
    messages = {m.id: m for m in (load_message(p, root) for p in sorted((root / "messages").rglob("*.md")))}
    scenarios = {s.id: s for s in (load_scenario(p, root) for p in sorted((root / "scenarios").glob("*.yaml")))}
    return Catalog(world=world_settings, messages=messages, scenarios=scenarios)


def problems(catalog: Catalog) -> list[str]:
    """Every rule that holds across files, as one list of sentences (empty when the catalog is sound)."""
    found: list[str] = []
    used: set[str] = set()
    for scenario in catalog.scenarios.values():
        sent: set[str] = set()
        routes = catalog.routes(scenario)
        for i, step in enumerate(scenario.steps):
            where = f"scenarios/{scenario.id}.yaml steps[{i}]"
            for ref in step.messages:
                message = catalog.messages.get(ref)
                if message is None:
                    found.append(f"{where}: no message {ref!r}")
                    continue
                if step.kind == "reply" and ref not in sent:
                    found.append(f"{where}: replies to {ref!r} before it was sent")
                if step.kind == "send":
                    if message.same_message_as and message.same_message_as not in sent:
                        found.append(f"{where}: {ref!r} is a redelivery of {message.same_message_as!r}, which must be sent in an earlier step")
                    sent.add(ref)
                    used.add(ref)
                if message.expect.run == "starts" and routes.get(message.expect.model.category) != message.expect.route:
                    found.append(f"{where}: {ref!r} expects a run in {message.expect.route!r}, but its category {message.expect.model.category!r} routes elsewhere here")
        if not any(step.kind == "pass" for step in scenario.steps):
            found.append(f"scenarios/{scenario.id}.yaml: runs no pass")
    for ref, message in catalog.messages.items():
        if ref not in used:
            found.append(f"messages/{ref}.md: no scenario sends it")
        if message.same_message_as and message.same_message_as not in catalog.messages:
            found.append(f"messages/{ref}.md: same_message_as names no message")
        elif message.same_message_as and catalog.messages[message.same_message_as].thread != message.thread:
            found.append(f"messages/{ref}.md: a redelivery is in its original's thread")
        if message.expect.run == "duplicate" and not (message.same_message_as or message.known_gap):
            found.append(f"messages/{ref}.md: only a redelivery (same_message_as) is a duplicate, unless it is a known gap")
    enabled = {d.strip() for d in catalog.world.get("SYSTEM_RUN_DOMAINS", "").split(",") if d.strip()}
    for domain in sorted(enabled):
        starts = [m for m in catalog.messages.values() if m.expect.run == "starts" and m.expect.route == domain and not m.known_gap]
        if len(starts) < MIN_STARTS_PER_DOMAIN:
            found.append(f"domain {domain}: {len(starts)} message(s) start a run there, at least {MIN_STARTS_PER_DOMAIN} are needed")
        if sum("suspected_attack" in (m.expect.labels or ()) for m in starts) < MIN_SUSPECTED_STARTS_PER_DOMAIN:
            found.append(f"domain {domain}: no run starts there labelled suspected_attack")
    for group in GROUPS:
        if sum(m.group == group for m in catalog.messages.values()) < MIN_MESSAGES_PER_GROUP:
            found.append(f"group {group}: fewer than {MIN_MESSAGES_PER_GROUP} messages")
    expected_flags = set().union(*(m.expect.flags for m in catalog.messages.values()))
    for flag in sorted(set(WEIGHTS) - expected_flags):
        found.append(f"flag {flag}: no message expects it, so nothing shows it is raised")
    for outcome in RUN_OUTCOMES:
        if not any(m.expect.run == outcome for m in catalog.messages.values()):
            found.append(f"run outcome {outcome}: no message expects it")
    return found
