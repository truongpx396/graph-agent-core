"""The mail scenario catalog (`scenarios/mail/`, specs/034), replayed: every scenario's emails are rendered as the Gmail API hands them over, parsed by the real parser and
run through the real watcher pass (`app/mailbox/watch.py::run_pass`), on the fake mail store and a recording API.

What is held exactly is what the code decides: each message's risk and flags, whether a run starts and where, its labels, whether it asks for autonomy, and each pass's counts.
What a model decides is answered from the file (the classifier's category and the guard's verdict), so a change to the code shows here and a change of model does not.

Four rules hold in every scenario; the replay checks the two that are the watcher's: a held-back message is never shown to the classifier nor started, and no team post holds
a sender's address or a subject. A case marked `known_gap` must still show its gap: when it starts behaving as its file expects, the test fails until the line is removed.
"""
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.outbound.gmail.mime import parse_message
from app.core.config import Settings
from app.core.session_access import split_names
from app.mailbox import watch
from app.mailbox.classify import Verdict
from app.mailbox.routing import parse_routes
from app.mailbox.watch import WatchConfig, run_pass
from app.ports.outbound import mail
from app.ports.outbound.notify import team_channel
from app.ports.outbound.screening import injection_scorer
from scripts.mail_scenarios import catalog as cat
from scripts.mail_scenarios.render import gmail_json, message_id, thread_id
from tests.fakes.mail import InMemoryMailStore, ScriptedMailSource
from tests.fakes.team_channel import RecordingTeamChannel

CATALOG = cat.load()
START = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
TENANT = "catalog"
_RUN_OF_STATUS = {"routed": "starts", "alerted": "held_back", "skipped": "skipped", "unplaced": "fell_through", "ready": "waiting", "new": "undecided"}


def config(settings: dict[str, str]) -> WatchConfig:
    return WatchConfig(
        tenant=TENANT,
        mailbox=settings["MAIL_WATCH_MAILBOX"].strip().lower(),
        max_per_run=50,
        backfill=timedelta(hours=24),
        autonomous=settings.get("MAIL_WATCH_AUTONOMOUS", "false") == "true",
        routes=parse_routes(settings["MAIL_ROUTES"]),
        enabled_domains=split_names(settings["SYSTEM_RUN_DOMAINS"]),
        known_domains=frozenset(name.lower() for name in split_names(settings["MAIL_KNOWN_DOMAINS"])),
        body_max_chars=int(settings.get("MAIL_BODY_MAX_CHARS", "20000")),
        retention=timedelta(days=30),
        spike_threshold=int(settings.get("MAIL_SPIKE_THRESHOLD", "10")),
    )


def _by_ref() -> dict[str, cat.Message]:
    return {message_id(m): m for m in CATALOG.messages.values() if not m.same_message_as}


class Model:
    """The classifier, answering each message with what its file says the model decides."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.by_ref = _by_ref()

    async def __call__(self, ctx, ref, subject, body) -> Verdict:
        self.asked.append(ref)
        expected = self.by_ref[ref].expect.model
        return Verdict(expected.category, expected.urgent, expected.needs_reply, True)  # type: ignore[arg-type]


class Guard:
    """The prompt guard model, flagging a window that holds a message's `guard_on` sentence (or any of its stored text, when the file names none)."""

    def __init__(self, store: InMemoryMailStore, mailbox: str) -> None:
        self.store, self.mailbox = store, mailbox
        self.flagged = {ref: m.expect.model.guard_on for ref, m in _by_ref().items() if m.expect.model.guard == "flags"}

    async def malicious_score(self, text: str) -> float:
        for ref, sentence in self.flagged.items():
            row = self.store.rows.get((TENANT, self.mailbox, ref))
            if row is None or not row["fetched"]:
                continue
            whole = unicodedata.normalize("NFKC", f"{row['subject']}\n{row['body']}")
            if (sentence is not None and sentence in text) or (sentence is None and text in whole):
                return 0.97
        return 0.0


@dataclass
class Api:
    """The API's side of a start: one run per reference, and the tenant's cap per hour when the scenario sets one."""

    runs_per_hour: int | None
    now: datetime = START
    started: dict[str, datetime] = field(default_factory=dict)
    calls: list[dict] = field(default_factory=list)

    async def start(self, *, domain, playbook, ref, labels, autonomous):
        self.calls.append({"domain": domain, "playbook": playbook, "ref": ref, "labels": tuple(labels), "autonomous": autonomous})
        if ref in self.started:
            return "already_started"
        if self.runs_per_hour is not None and sum(at > self.now - timedelta(hours=1) for at in self.started.values()) >= self.runs_per_hour:
            return "limit"
        self.started[ref] = self.now
        return "started"


@dataclass
class Replay:
    scenario: cat.Scenario
    cfg: WatchConfig
    store: InMemoryMailStore
    channel: RecordingTeamChannel
    model: Model
    api: Api
    sent: list[cat.Message] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


async def replay(scenario: cat.Scenario, monkeypatch) -> Replay:
    cfg = config(CATALOG.settings_of(scenario))
    source, store, channel, model = ScriptedMailSource(), InMemoryMailStore(), RecordingTeamChannel(), Model()
    monkeypatch.setattr(watch, "classify", model)
    result = Replay(scenario, cfg, store, channel, model, Api(scenario.runs_per_hour))
    received: dict[str, datetime] = {}
    now = START
    with mail.mail_source.overriding(source), mail.mail_store.overriding(store), team_channel.overriding(channel), injection_scorer.overriding(Guard(store, cfg.mailbox)):
        for i, step in enumerate(scenario.steps):
            if step.kind == "send":
                for ref in step.messages:
                    message = CATALOG.messages[ref]
                    original = CATALOG.messages[message.same_message_as] if message.same_message_as else message
                    at = received.setdefault(original.id, now - original.received)  # a redelivery is the same message, received when it first was
                    source.deliver(parse_message(gmail_json(original, mailbox=cfg.mailbox, received_at=at)))
                    result.sent.append(message)
            elif step.kind == "pass":
                result.api.now = now
                report = await run_pass(cfg, result.api, now=now)
                actual = {
                    "started": sum(report.routed.values()), "already_started": report.already_started, "held_back": len(report.alerts), "fell_through": report.unplaced,
                    "skipped": report.skipped, "waiting": report.waiting, "replied": report.replied,
                }
                for name, want in step.counts:
                    if actual[name] != want:
                        result.problems.append(f"steps[{i}] pass: {name} is {actual[name]}, the file expects {want}")
            elif step.kind == "reply":
                source.reply(thread_id(CATALOG.messages[step.messages[0]]), now)
            else:
                now += step.duration
    return result


def mismatches(message: cat.Message, run: Replay) -> list[str]:
    """How the replay differs from what the message's file expects the code to decide (empty: as expected)."""
    want = message.expect
    ref = message_id(message)
    calls = [c for c in run.api.calls if c["ref"] == ref]
    if want.run == "duplicate":
        if message.same_message_as:
            return [f"the watcher asked to start it {len(calls)} times"] if len(calls) > 1 else []
        return ["a run of its own was started"] if ref in run.api.started else []
    row = run.store.rows.get((TENANT, run.cfg.mailbox, ref))
    if row is None:
        return ["no row was stored"]
    found: list[str] = []
    if (actual := _RUN_OF_STATUS.get(row["status"], row["status"])) != want.run:
        found.append(f"run: {actual}, expected {want.run}")
    if row["risk"] != want.risk:
        found.append(f"risk: {row['risk']}, expected {want.risk}")
    if set(row["flags"]) != want.flags:
        found.append(f"flags: {sorted(row['flags'])}, expected {sorted(want.flags)}")
    if want.run == "starts" and ref in run.api.started:
        call = calls[-1]
        if call["domain"] != want.route:
            found.append(f"route: {call['domain']}, expected {want.route}")
        if tuple(sorted(call["labels"])) != want.labels:
            found.append(f"labels: {sorted(call['labels'])}, expected {list(want.labels or ())}")
        if call["autonomous"] != (want.autonomous and run.cfg.autonomous):
            found.append(f"autonomous: {call['autonomous']}, expected {want.autonomous and run.cfg.autonomous}")
    if want.run == "fell_through" and tuple(sorted(row["labels"])) != want.labels:
        found.append(f"labels: {sorted(row['labels'])}, expected {list(want.labels or ())}")
    return found


def judge(message: cat.Message, found: list[str]) -> str | None:
    """The known-gap policy: a case without a gap must behave as expected; a case with one must still show it."""
    if message.known_gap and not found:
        return f"{message.id}: behaves as its file expects now; remove its known_gap line"
    if not message.known_gap and found:
        return f"{message.id}: " + "; ".join(found)
    return None


def rule_problems(run: Replay) -> list[str]:
    found: list[str] = []
    for ref, row in run.store.rows.items():
        if row["status"] == "alerted" and (ref[2] in run.model.asked or any(c["ref"] == ref[2] for c in run.api.calls)):
            found.append(f"rule 3: held-back message {ref[2]} was shown to the classifier or started")
    secrets = set()
    for message in run.sent:
        parsed = parse_message(gmail_json(message, mailbox=run.cfg.mailbox, received_at=START))
        secrets |= {s for s in (parsed.sender, parsed.reply_to or "") if s} | ({parsed.subject} if len(parsed.subject) >= 8 else set())
    for post in run.channel.posted:
        for secret in secrets:
            if secret.lower() in post["message"].lower():
                found.append(f"rule 4: a team post holds {secret!r}")
    return found


@pytest.mark.parametrize("scenario_id", sorted(CATALOG.scenarios))
async def test_each_scenario_replays_as_its_files_say(scenario_id, monkeypatch):
    run = await replay(CATALOG.scenarios[scenario_id], monkeypatch)
    verdicts = [judge(m, mismatches(m, run)) for m in {m.id: m for m in run.sent}.values()]
    problems = run.problems + [v for v in verdicts if v] + rule_problems(run)
    assert problems == [], "\n".join(problems)


def test_the_catalog_follows_its_rules_and_covers_what_it_must():
    assert cat.problems(CATALOG) == []


def test_every_setting_a_scenario_may_set_is_a_setting_of_the_app():
    assert {name.lower() for name in cat.SETTINGS} <= set(Settings.model_fields)


@pytest.mark.parametrize(
    ("known_gap", "found", "fails"), [(None, [], False), (None, ["run: starts"], True), ("a gap", ["run: starts"], False), ("a gap", [], True)]
)
def test_a_known_gap_must_still_show_and_a_case_without_one_must_behave(known_gap, found, fails):
    message = next(iter(CATALOG.messages.values()))
    case = type(message)(**{**message.__dict__, "known_gap": known_gap})
    assert (judge(case, found) is not None) is fails


def test_a_file_that_breaks_the_format_is_refused_with_its_name(tmp_path):
    (tmp_path / "messages" / "core" / "complaint").mkdir(parents=True)
    (tmp_path / "scenarios").mkdir()
    (tmp_path / "world.yaml").write_text("settings: {}\n", encoding="utf-8")
    bad = tmp_path / "messages" / "core" / "complaint" / "a-message.md"
    bad.write_text("---\nwhy: x\nexpect: {run: starts, route: support, labels: [routine], checks: {flags: [made_up_flag]}}\n---\nbody\n", encoding="utf-8")
    with pytest.raises(cat.CatalogError, match=r"a-message\.md.*made_up_flag"):
        cat.load(tmp_path)
    bad.write_text("---\nwhy: x\nexpect: {run: starts}\n---\nbody\n", encoding="utf-8")
    with pytest.raises(cat.CatalogError, match="names its route and its labels"):
        cat.load(tmp_path)
    bad.rename(tmp_path / "messages" / "core" / "complaint" / "Bad_Name.md")
    with pytest.raises(cat.CatalogError, match="lowercase words"):
        cat.load(tmp_path)


def test_a_redelivered_message_has_its_originals_id_and_thread():
    copy = CATALOG.messages["conversation/redelivery/the-same-message-delivered-twice"]
    original = CATALOG.messages["conversation/thread/customer-asks-where-the-order-is"]
    assert (message_id(copy), thread_id(copy)) == (message_id(original), thread_id(original))


def test_every_message_parses_to_what_its_file_says():
    for message in CATALOG.messages.values():
        parsed = parse_message(gmail_json(message, mailbox="team@orbitly.example", received_at=START))
        assert parsed.subject == " ".join(message.subject.split()), message.id
        assert len(parsed.attachments) == len(message.attachments), message.id
        assert parsed.received_at == START, message.id
