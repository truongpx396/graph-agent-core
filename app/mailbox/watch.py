"""One pass of the team-mailbox watcher (specs/033): the pipeline `scripts/jobs/mail_watch.py` runs on a schedule.

    list ids -> store them with the cursor -> fetch bodies -> check -> classify -> route -> start runs -> tell the team -> forget the old

Every step reads the table, not the step before it, so a pass that stops anywhere (the mailbox is down, the model is down, the cap is reached, a crash) loses nothing: what it did
not finish is still in its earlier status and the next pass takes it up. Ids are stored and the cursor advanced in ONE transaction before any body is fetched, so a flood or a
crash cannot lose a message, and a status moves forward only (compare-and-set in the store), so two passes cannot decide or start one message twice.

What is NOT done here, on purpose:
- Nothing is sent, labelled, archived or deleted in the mailbox: the source is read-only (`app/ports/outbound/mail.py`).
- No run is started in this process. `RunStarter` is the one port out, and its implementation calls the API through the front door as a service account like any other client:
  the API stays the only producer of the queue, and the cap, the one-run-per-reference rule and the approval gate are the API's (constitution Principle II).
- The model never sees the checks' flags and chooses nothing but a category and two booleans; routing and labels are code (`routing.py`).
"""
import logging
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal, Protocol

from app.core import metrics, moderation
from app.core.config import Settings
from app.core.security import SecurityCtx
from app.core.session_access import split_names
from app.core.system_runs import valid_ref
from app.mailbox import checks
from app.mailbox.classify import ClassifierUnavailableError, Verdict, classify
from app.mailbox.routing import (
    REASON_CLASSIFIER_FAILED,
    Decision,
    Route,
    decide,
    labels_for,
    parse_routes,
    wants_autonomy,
)
from app.ports.outbound import mail
from app.ports.outbound.mail import (
    MAX_ATTEMPTS,
    MailMessage,
    MailNotConfiguredError,
    MailSourceError,
)
from app.ports.outbound.notify import team_channel

logger = logging.getLogger(__name__)

PRINCIPAL = "mail-watch"  # whose budget the classifier's calls are charged to, and the name in its log lines; never a person
CHANNEL = "team-mailbox"
CLASSIFIER_FAILURES_THEN_STOP = 3  # consecutive: the model or the budget is down, so the rest of the pass would only fail the same way
START_FAILURES_THEN_STOP = 3
CLEANUP_LIMIT = 1_000
REPLY_LOOKBACK = timedelta(days=8)  # the review's week and a day: an older message is no longer asked about, and the Sent list stays short
REPLY_CHECK_LIMIT = 500  # rows looked up per pass, oldest first; the rest next pass
# The prompt guard model reads 512 tokens (about 2,000 characters); it used to get the first 4,000 and never scored the rest (specs/034). Now the whole stored text, in windows.
_GUARD_WINDOW = 1_500
_GUARD_OVERLAP = 200
_OVERLAP = timedelta(minutes=10)  # a time-window scan starts a little before the newest message it has: the table's unique key absorbs the repeat
REASON_OWN_MAIL = "own_mail"
REASON_AUTOMATIC = "automatic"
REASON_BAD_REF = "bad_reference"

StartResult = Literal["started", "already_started", "limit", "forbidden", "rejected", "failed"]


class SignInRefusedError(RuntimeError):
    """The service account could not sign in. Never retried within a pass: a wrong password repeated locks the account, and a retry cannot fix a wrong one."""


class RunStarter(Protocol):
    async def start(self, *, domain: str, playbook: str, ref: str, labels: tuple[str, ...], autonomous: bool) -> StartResult:
        """`started` / `already_started`: a run exists for this reference (the API derived its thread from tenant, domain, playbook and reference). `limit`: the tenant's cap (429).
        `forbidden`: the account may not start runs here (403). `rejected`: the API refuses the request itself (422: a playbook the domain lacks). Both are a setting for an operator.
        `failed`: anything else, retried. Raises `SignInRefusedError`."""
        ...


@dataclass(frozen=True)
class WatchConfig:
    tenant: str
    mailbox: str
    max_per_run: int
    backfill: timedelta
    autonomous: bool
    routes: dict[str, Route]
    enabled_domains: frozenset[str]
    known_domains: frozenset[str]
    body_max_chars: int
    retention: timedelta
    spike_threshold: int

    @classmethod
    def from_settings(cls, s: Settings) -> "WatchConfig":
        return cls(
            tenant=s.mail_watch_tenant,
            mailbox=s.mail_watch_mailbox.strip().lower(),
            max_per_run=s.mail_watch_max_per_run,
            backfill=timedelta(hours=s.mail_watch_backfill_hours),
            autonomous=s.mail_watch_autonomous,
            routes=parse_routes(s.mail_routes),
            enabled_domains=split_names(s.system_run_domains),
            known_domains=frozenset(name.lower() for name in split_names(s.mail_known_domains)),
            body_max_chars=s.mail_body_max_chars,
            retention=timedelta(days=s.mail_retention_days),
            spike_threshold=s.mail_spike_threshold,
        )


@dataclass(frozen=True)
class Alert:
    ref: str
    sender_domain: str  # already cleaned
    flags: tuple[str, ...]


@dataclass
class Report:
    """What a pass did, in counts and closed words only: this is what the digest and the log are built from, so it holds no subject, sender address or body."""

    outcome: str = "ok"  # ok | source_failed | signin_refused | start_refused | not_configured (`agent_mail_watch_runs_total`)
    stored: int = 0
    fetched: int = 0
    resynced: bool = False
    routed: Counter[str] = field(default_factory=Counter)  # by domain
    already_started: int = 0
    alerts: list[Alert] = field(default_factory=list)
    unplaced: int = 0
    skipped: int = 0
    waiting: int = 0
    start_failed: int = 0
    forgotten: int = 0
    replied: int = 0  # rows marked answered this pass (the team replied from the mailbox in their thread)

    @property
    def nothing_to_say(self) -> bool:
        return not (self.stored or self.routed or self.already_started or self.alerts or self.unplaced or self.waiting or self.start_failed or self.outcome != "ok")


def _domain_of(address: str) -> str:
    return address.rsplit("@", 1)[1] if "@" in address else ""


def clean_domain(domain: str) -> str:
    """A sender's domain is attacker-written; before it is put into a notice it is cut to the characters a domain name has."""
    return re.sub(r"[^a-z0-9.-]", "", domain.lower())[:100]


def clean_flags(flags: Sequence[str]) -> tuple[str, ...]:
    return tuple(re.sub(r"[^a-z_]", "", flag) for flag in flags)


def alert_text(alert: Alert) -> str:
    shown = ", ".join(alert.flags) or "no flag"
    return f"Mail held back and not started ({shown}). Sender domain: {alert.sender_domain or 'unknown'}. Reference: {alert.ref}."


def digest_text(report: Report) -> str:
    parts = [f"{report.stored} new"]
    if report.routed:
        parts.append("started " + ", ".join(f"{count} in {domain}" for domain, count in sorted(report.routed.items())))
    if report.already_started:
        parts.append(f"{report.already_started} already started")
    if report.alerts:
        parts.append(f"{len(report.alerts)} held back")
    if report.unplaced:
        parts.append(f"{report.unplaced} not placed")
    if report.waiting:
        parts.append(f"{report.waiting} waiting for the team's run limit")
    if report.start_failed:
        parts.append(f"{report.start_failed} could not be started")
    return "Team mailbox: " + "; ".join(parts) + "."


async def peek(cfg: WatchConfig, *, now: datetime) -> mail.MailIds:
    """The listing a pass would make, with nothing stored: how an operator checks the mailbox credentials. Raises what the source raises."""
    store = mail.mail_store.get()
    cursor = await store.cursor(cfg.tenant, cfg.mailbox)
    return await mail.mail_source.get().list_new(cursor, since=await _since(cfg, now))


async def _since(cfg: WatchConfig, now: datetime) -> datetime:
    newest = await mail.mail_store.get().last_received_at(cfg.tenant, cfg.mailbox)
    floor = now - cfg.backfill
    return max(floor, newest - _OVERLAP) if newest is not None else floor


def _stored_text(message: MailMessage, limit: int) -> tuple[str, bool]:
    return message.text[:limit], len(message.text) > limit


async def _read(cfg: WatchConfig, report: Report, now: datetime) -> None:
    store, source = mail.mail_store.get(), mail.mail_source.get()
    cursor = await store.cursor(cfg.tenant, cfg.mailbox)
    try:
        found = await source.list_new(cursor, since=await _since(cfg, now))
    except MailNotConfiguredError:
        report.outcome = "not_configured"
        return
    except MailSourceError as exc:
        report.outcome = "source_failed"
        logger.warning("mail_watch_list_failed", extra={"error": str(exc)})  # the adapter's text names a status or a class, never a credential
        return
    report.resynced = found.resynced
    if found.resynced:
        logger.warning("mail_watch_cursor_lost", extra={"since_hours": cfg.backfill.total_seconds() / 3600})
    report.stored = await store.add_ids(cfg.tenant, cfg.mailbox, found.ids, found.cursor)

    for message_id in await store.to_fetch(cfg.tenant, cfg.mailbox, cfg.max_per_run):
        try:
            message = await source.get(message_id)
        except MailSourceError as exc:
            report.outcome = "source_failed"
            logger.warning("mail_watch_fetch_failed", extra={"error": str(exc)})
            return
        if message is None:
            await store.gone(cfg.tenant, cfg.mailbox, message_id)
            report.skipped += 1
            metrics.agent_mail_items_total.labels(outcome="skipped").inc()
            continue
        flags = checks.message_flags(message, mailbox=cfg.mailbox, known_domains=cfg.known_domains)  # on the message as it came: the invisible characters are a flag
        cleaned = checks.clean_message(message)  # what is stored, screened, classified and read by the agent
        body, truncated = _stored_text(cleaned, cfg.body_max_chars)
        await store.save_message(cfg.tenant, cfg.mailbox, cleaned, body=body, body_truncated=truncated, flags=flags)
        report.fetched += 1


async def _prompt_guard_flags(item: mail.MailItem) -> tuple[str, ...]:
    """The pattern layer and the ml-service prompt guard, on all of the text a person's agent would read (NFKC first: full-width letters are an instruction a regex
    misses). A check that cannot run is not a flag (`moderation` fails open and counts it)."""
    text = unicodedata.normalize("NFKC", f"{item.subject}\n{item.body}")
    result = await moderation.screen_windows(text, window=_GUARD_WINDOW, overlap=_GUARD_OVERLAP)
    return () if result.allowed else (checks.INJECTION_TEXT,)


async def _decide(cfg: WatchConfig, report: Report) -> None:
    store = mail.mail_store.get()
    ctx = SecurityCtx(tenant=cfg.tenant, principal=PRINCIPAL, claims={})
    consecutive_failures = 0
    for item in await store.to_decide(cfg.tenant, cfg.mailbox, cfg.max_per_run):
        if item.sender and item.sender == cfg.mailbox:  # a reply the team sent is not an event
            if await store.decide(
                cfg.tenant, cfg.mailbox, item.message_id, to="skipped", risk="clean", flags=item.flags, category=None, labels=(), route=None, reason=REASON_OWN_MAIL
            ):
                report.skipped += 1
                metrics.agent_mail_items_total.labels(outcome="skipped").inc()
            continue

        history = await store.sender_history(cfg.tenant, item)
        own_domain = bool(item.sender_domain) and item.sender_domain == _domain_of(cfg.mailbox)
        flags = checks.merge(item.flags, checks.history_flags(item.subject, item.body, history, spike_threshold=cfg.spike_threshold, own_domain=own_domain))
        if checks.AUTO_GENERATED in flags and checks.risk_of(flags) != "hostile":
            # No person wrote it (an out-of-office, a bounce, a bulk mailing): nothing to start, and not worth a guard or a classifier call. A hostile one (a spoofed bounce
            # with an executable) is still held back below, so the team hears of it.
            if await store.decide(
                cfg.tenant, cfg.mailbox, item.message_id, to="skipped", risk=checks.risk_of(flags), flags=flags, category=None, labels=(), route=None, reason=REASON_AUTOMATIC
            ):
                report.skipped += 1
                metrics.agent_mail_items_total.labels(outcome="skipped").inc()
            continue
        if checks.risk_of(flags) != "hostile":  # a message already held back is not sent to the guard nor the model
            flags = checks.merge(flags, await _prompt_guard_flags(item))

        first_time = history.from_sender_before == 0
        verdict: Verdict | None = None
        if checks.risk_of(flags) != "hostile":
            try:
                verdict = await classify(ctx, item.message_id, item.subject, item.body)
            except ClassifierUnavailableError:
                consecutive_failures += 1
                if await store.failed_attempt(cfg.tenant, cfg.mailbox, item.message_id) >= MAX_ATTEMPTS:
                    await _record(cfg, report, item, _classifier_gave_up(flags, first_time=first_time, has_attachment=bool(item.attachments)))
                if consecutive_failures >= CLASSIFIER_FAILURES_THEN_STOP:
                    return
                continue
            consecutive_failures = 0

        decision = decide(
            flags=flags,
            verdict=verdict,
            first_time_sender=first_time,
            has_attachment=bool(item.attachments),
            routes=cfg.routes,
            enabled_domains=cfg.enabled_domains,
        )
        await _record(cfg, report, item, decision)


def _classifier_gave_up(flags: tuple[str, ...], *, first_time: bool, has_attachment: bool) -> Decision:
    """Three passes could not get an answer for this message: it is stopped as unplaced rather than held in every later pass. Nothing was started on a guess."""
    risk = checks.risk_of(flags)
    labels = labels_for(verdict=None, risk=risk, first_time_sender=first_time, has_attachment=has_attachment)
    return Decision("unplaced", risk, flags, None, labels, None, REASON_CLASSIFIER_FAILED)


async def _record(cfg: WatchConfig, report: Report, item: mail.MailItem, decision: Decision) -> None:
    won = await mail.mail_store.get().decide(
        cfg.tenant,
        cfg.mailbox,
        item.message_id,
        to=decision.status,
        risk=decision.risk,
        flags=decision.flags,
        category=decision.category,
        labels=decision.labels,
        route=(decision.route.domain, decision.route.playbook) if decision.route else None,
        reason=decision.reason,
    )
    if not won:  # another pass decided it first: it also counted and told
        return
    if decision.status == "alerted":
        report.alerts.append(
            Alert(ref=item.message_id if valid_ref(item.message_id) else "unknown", sender_domain=clean_domain(item.sender_domain), flags=clean_flags(decision.flags))
        )
        metrics.agent_mail_items_total.labels(outcome="alerted").inc()
    elif decision.status == "unplaced":
        report.unplaced += 1
        metrics.agent_mail_items_total.labels(outcome="unplaced").inc()
        logger.info("mail_watch_unplaced", extra={"reason": decision.reason})


async def _start(cfg: WatchConfig, starter: RunStarter, report: Report) -> None:
    store = mail.mail_store.get()
    rows = await store.to_start(cfg.tenant, cfg.mailbox, cfg.max_per_run)
    failures = 0
    for position, item in enumerate(rows):
        if not valid_ref(item.message_id):  # the API would refuse it (422); not worth a call
            if await store.settle(cfg.tenant, cfg.mailbox, item.message_id, to="unplaced", reason=REASON_BAD_REF):
                report.unplaced += 1
                metrics.agent_mail_items_total.labels(outcome="unplaced").inc()
            continue
        route = await store.route_of(cfg.tenant, cfg.mailbox, item.message_id)
        if route is None:  # settled by another pass between the listing and now
            continue
        domain, playbook = route
        try:
            result = await starter.start(
                domain=domain, playbook=playbook, ref=item.message_id, labels=item.labels, autonomous=wants_autonomy(item, operator_enabled=cfg.autonomous)
            )
        except SignInRefusedError:
            report.outcome = "signin_refused"
            _wait(report, len(rows) - position)
            return
        if result in ("started", "already_started"):
            if await store.settle(cfg.tenant, cfg.mailbox, item.message_id, to="routed"):
                if result == "started":
                    report.routed[domain] += 1
                else:
                    report.already_started += 1
                metrics.agent_mail_items_total.labels(outcome="routed").inc()
            failures = 0
        elif result == "limit":  # the tenant's cap: everything after this one would be refused the same way
            _wait(report, len(rows) - position)
            return
        elif result in ("forbidden", "rejected"):
            # Not a role or a domain (403), or a playbook the domain does not have (422: the reference and the labels were checked before the call, so what is left is the route
            # table). An operator must fix it, every further call would fail the same way, and the rows are kept: marking them `unplaced` would lose them for good.
            report.outcome = "start_refused"
            _wait(report, len(rows) - position)
            return
        else:
            failures += 1
            report.start_failed += 1
            metrics.agent_mail_items_total.labels(outcome="start_failed").inc()
            if failures >= START_FAILURES_THEN_STOP:
                _wait(report, len(rows) - position - 1)
                return


async def _note_replies(cfg: WatchConfig, report: Report, now: datetime) -> None:
    """Marks the routed rows the team has answered: a message the mailbox sent in their thread (its Sent folder, read-only). The weekly review lists the ones still waiting
    48 hours after they arrived (pattern 154). Skipped when the source already failed in this pass. A thread counts as answered for every waiting row in it once any message
    was sent in it after the OLDEST waiting row arrived: the list says which threads, not when, so a reply sent between two messages of one thread covers the later one too."""
    if report.outcome != "ok":
        return
    store = mail.mail_store.get()
    waiting = await store.awaiting_reply(cfg.tenant, cfg.mailbox, since=now - REPLY_LOOKBACK, limit=REPLY_CHECK_LIMIT)
    if not waiting:
        return
    try:
        sent = await mail.mail_source.get().sent_thread_ids(since=min(w.received_at for w in waiting))
    except MailSourceError as exc:
        report.outcome = "source_failed"
        logger.warning("mail_watch_replies_failed", extra={"error": str(exc)})
        return
    report.replied = await store.mark_replied(cfg.tenant, cfg.mailbox, [w.message_id for w in waiting if w.thread_id in sent], at=now)


def _wait(report: Report, count: int) -> None:
    report.waiting += count
    metrics.agent_mail_items_total.labels(outcome="waiting").inc(count)


async def _tell(report: Report, tenant: str) -> None:
    """A held-back message is critical, and so is a pass that could not do its work (the mailbox unread, the account refused): mail is waiting and nobody is
    handling it. The digest of a pass that worked is not (specs/034, Part 4)."""
    channel = team_channel.get()
    for alert in report.alerts:
        await channel.post(CHANNEL, alert_text(alert), tenant=tenant, severity="critical")
    if not report.nothing_to_say:
        await channel.post(CHANNEL, digest_text(report), tenant=tenant, severity="info" if report.outcome == "ok" else "critical")


async def run_pass(cfg: WatchConfig, starter: RunStarter, *, now: datetime) -> Report:
    """One pass. Never raises for a source, model or API that is down: those are in `Report.outcome` and the counters, and the rows keep their place."""
    report = Report()
    await _read(cfg, report, now)
    if report.outcome == "not_configured":
        metrics.agent_mail_watch_runs_total.labels(outcome="not_configured").inc()
        return report
    await _decide(cfg, report)
    await _start(cfg, starter, report)
    await _note_replies(cfg, report, now)
    report.forgotten = await mail.mail_store.get().forget_before(cfg.tenant, cfg.mailbox, now - cfg.retention, CLEANUP_LIMIT)
    await _tell(report, cfg.tenant)
    metrics.agent_mail_watch_runs_total.labels(outcome=report.outcome).inc()
    return report
