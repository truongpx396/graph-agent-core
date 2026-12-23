"""The finance drop folder: a file put in the object store under `<prefix>/inbox/<kind>/` is read, stored, told to the team and, when a run helps, a run is started (docs/FINANCE_CONTROL.md).

| folder        | what happens                                                                                                                              |
|---------------|-------------------------------------------------------------------------------------------------------------------------------------------|
| `statements/` | MT940, camt.053 or a bank CSV: every statement must foot or the file is refused whole; then a `daily-bank-check` run, `check-<day>-<id>` |
| `bills/`      | the ERP's bill export, one row per bill, nothing guessed                                                                                  |
| `vendors/`    | the ERP's vendor list (the names a bank may print for a vendor)                                                                           |
| `batches/`    | a payment run's CSV or pain.001: screened against the books; a batch that is not safe starts a `payment-batch-screen` run                |

A file that went in moves to `done/<kind>/<UTC stamp>-<name>`, one that did not to `refused/<kind>/...`; each has a `.txt` beside it with what a person needs (a refusal's reason names accounts and
lines, which the team channel never carries). The team is told counts and file names only. The same processing is idempotent end to end (ledger ids, a batch's digest, a run's reference), so a crash between
"stored" and "moved" repeats harmlessly. A file that fails for a reason that is not the file's (the database is down) stays where it is and is tried again; after `MAX_ATTEMPTS` it is refused.

This module has no loop and no entrypoint: `finance_jobs.py` calls `process_inbox` on every tick.
"""
import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from app.adapters.inbound.channels.door import make_http_client
from app.core import metrics
from app.core.config import settings
from app.domains.finance import usecases
from app.domains.finance.rules.ledger_files import InvoiceOptions
from app.domains.finance.rules.reconciliation import InvoiceKind
from app.domains.finance.rules.statement_files import CSV_PRESETS, CsvOptions
from app.mailbox.watch import RunStarter, SignInRefusedError
from app.ports.outbound import storage
from app.ports.outbound.notify import team_channel
from scripts.jobs.finance_batch_screen import CHANNEL, DOMAIN, batch_ref
from scripts.jobs.finance_batch_screen import PLAYBOOK as BATCH_PLAYBOOK
from scripts.jobs.finance_daily_check import PLAYBOOK as CHECK_PLAYBOOK
from scripts.jobs.mail_watch import ApiRunStarter

logger = logging.getLogger(__name__)

KINDS = ("statements", "bills", "vendors", "batches")
MAX_BYTES = 10_000_000  # a statement or an export a person looks at; a larger file is a different job
MAX_ATTEMPTS = 3
STUCK = -1  # in `attempts`: the file was handled and moved but the store did not let it go from the inbox (the adapter's delete never raises), so it is not handled again by this process
SUBMITTED_BY = "the drop folder"

Severity = Literal["info", "critical"]


@dataclass(frozen=True)
class Outcome:
    refused: bool = False
    detail: str = ""  # what a person reads beside the file: it may name an account or a line, so it never goes to the team channel
    notice: str | None = None  # what the team channel is told: counts and file names only; None when nothing is new
    severity: Severity = "info"
    run: tuple[str, str] | None = None  # (playbook, reference) to start


def _refusal(what: str, name: str, reason: str) -> Outcome:
    return Outcome(
        refused=True,
        detail=reason,
        notice=f"{what} {name} was refused and nothing was stored. The reason is beside the file in the drop folder (refused/).",
        severity="critical",
    )


def _csv_options() -> CsvOptions:
    """What a bank's CSV does not say, from the settings; a currency is not guessed."""
    if not settings.finance_drop_currency.strip():
        raise ValueError("a CSV statement does not say its currency: set FINANCE_DROP_CURRENCY (and FINANCE_DROP_FORMAT if its dates and numbers are not ISO)")
    if settings.finance_drop_format not in CSV_PRESETS:
        raise ValueError(f"FINANCE_DROP_FORMAT is one of {', '.join(sorted(CSV_PRESETS))}")
    return CsvOptions(fmt=CSV_PRESETS[settings.finance_drop_format], account=settings.finance_drop_account, currency=settings.finance_drop_currency.strip().upper())


def _invoice_options() -> InvoiceOptions:
    if settings.finance_drop_format not in CSV_PRESETS:
        raise ValueError(f"FINANCE_DROP_FORMAT is one of {', '.join(sorted(CSV_PRESETS))}")
    return InvoiceOptions(fmt=CSV_PRESETS[settings.finance_drop_format], currency=settings.finance_drop_currency.strip().upper() or None)


async def _statement(tenant: str, name: str, raw: bytes) -> Outcome:
    try:
        options = _csv_options() if name.lower().endswith(".csv") else None
        check, results = await usecases.import_statement_file(tenant, name, raw, None, options)
    except ValueError as exc:  # unreadable, does not foot, or a different statement already on file for the account and day: the file is the person's to fix
        return _refusal("Statement file", name, str(exc))
    added = sum(r.lines_added for r in results)
    unchanged = sum(r.lines_unchanged for r in results)
    if added == 0:
        return Outcome(detail=f"{len(check.statements)} statement(s) add up; every line was already on file, so nothing was added.")
    gaps = f"; {len(check.gaps)} gap(s) between statements (one may be missing)" if check.gaps else ""
    day: date = max(c.statement.end for c in check.statements)
    traced = await usecases.trace_period(tenant, min(c.statement.start for c in check.statements), day)
    t = traced.trace
    problems = (
        f" {len(t.outside)} payment(s) left the bank that no approved payment run asked for, {len(t.redirected)} to another account than the run's, {len(t.different)} for another amount than the run's and {len(t.twice)} twice."
        if t.problems
        else ""
    )
    return Outcome(
        detail="\n".join(
            [
                f"{len(check.statements)} statement(s) add up; {added} line(s) added, {unchanged} already on file.",
                *check.gaps,
                *(f"outside any run: {ln.id} {ln.posted} {ln.amount} {ln.currency} to {ln.counterparty}" for ln in t.outside),
                *(f"to another account than the run's: {x.bank.id} {x.bank.amount} {x.bank.currency} to {x.bank.counterparty_account}, run {x.payment.run_id} asked for {x.payment.line.account}" for x in t.redirected),
                *(f"another amount than the run's: {x.bank.id} {x.bank.amount} {x.bank.currency}, run {x.payment.run_id} asked {x.payment.line.amount}" for x in t.different),
                *(f"twice under one reference: {x.bank.id} {x.bank.amount} {x.bank.currency}, run {x.payment.run_id}" for x in t.twice),
            ]
        ),
        notice=f"Statement file {name}: {len(check.statements)} statement(s) add up, {added} line(s) added, {unchanged} already on file{gaps}.{problems} A bank check was started.",
        severity="critical" if t.problems else "info",
        run=(CHECK_PLAYBOOK, f"check-{day.isoformat()}-{hashlib.sha256(raw).hexdigest()[:8]}"),
    )


async def _bills(tenant: str, name: str, raw: bytes) -> Outcome:
    try:
        check, result = await usecases.import_invoice_file(tenant, name, raw, None, None, _invoice_options())
    except ValueError as exc:
        return _refusal("Bill file", name, str(exc))
    recheck = f"; {len(result.actions_to_recheck)} open hold(s) are on an invoice that changed and need a look" if result.actions_to_recheck else ""
    unread = f"; {len(check.file.unread)} row(s) could not be read and are counted as excluded" if check.file.unread else ""
    bills = sum(1 for i in check.file.invoices if i.kind is InvoiceKind.INVOICE)
    # What a real export holds besides bills, and a bill with no number, are said in the notice by count (never a vendor or an amount) and row by row beside the file.
    left = f"; {len(check.file.left_out)} row(s) left out because they are not live bills (a void bill, a payment, a total line)" if check.file.left_out else ""
    unnumbered = sum(1 for i in check.file.invoices if not i.number)
    blank = f"; {unnumbered} bill(s) have no number, so a bank's memo cannot name them and only their amount can place them" if unnumbered else ""
    text = (
        f"Bill file {name}: {bills} invoice(s) and {len(check.file.invoices) - bills} credit note(s) read, {result.invoices_added} new, "
        f"{result.invoices_unchanged} already on file, {len(result.invoices_changed)} changed{unread}{left}{blank}{recheck}."
    )
    rows = [*(f"could not read row {row}: {why}" for row, why in check.file.unread), *(f"left out row {row}: {why}" for row, why in check.file.left_out), *check.file.notes]
    return Outcome(detail="\n".join([text, *rows]), notice=text)


async def _vendors(tenant: str, name: str, raw: bytes) -> Outcome:
    try:
        result = await usecases.import_vendor_file(tenant, name, raw)
    except ValueError as exc:
        return _refusal("Vendor list", name, str(exc))
    changed = result.contacts.changed
    text = f"Vendor list {name}: {result.vendors} vendor(s), {result.contacts.added} phone or email added"
    if changed:
        # A vendor's phone or email changing, and then its bank account, is the usual shape of a fraud (pattern 196): the team is told how many, and the note beside the file says which.
        text += f"; {len(changed)} vendor(s) now have a different phone or email than before, which a person should confirm with the vendor on the number they already had"
    if result.held:
        # The other order: the request to change the bank account came first and its hold is still open, so a phone that moved now is the callback being swapped.
        text += f"; {len(result.held)} of them have a hold for changed bank details still open, so the new number must not be the one called"
    held = [f"held for changed bank details, contact moved after the request: {vendor}" for vendor in result.held]
    return Outcome(detail="\n".join([text + ".", *(f"changed: {vendor} ({kind})" for vendor, kind in changed), *held]), notice=text + ".", severity="critical" if changed else "info")


async def _batch(tenant: str, name: str, raw: bytes) -> Outcome:
    try:
        submitted = await usecases.submit_batch(tenant, SUBMITTED_BY, name, raw)
    except ValueError as exc:
        return _refusal("Payment file", name, str(exc))
    verdict = submitted.verdict
    return Outcome(
        detail=usecases.report(list(submitted.batch.lines), verdict, only_flagged=True),
        notice=usecases.notice_text(verdict, SUBMITTED_BY) if submitted.new else None,  # the same file again was told once already
        severity="info" if verdict.safe else "critical",
        run=None if verdict.safe else (BATCH_PLAYBOOK, batch_ref(verdict.digest)),
    )


_HANDLERS: dict[str, Callable[[str, str, bytes], Awaitable[Outcome]]] = {"statements": _statement, "bills": _bills, "vendors": _vendors, "batches": _batch}


def locate(key: str, prefix: str) -> tuple[str, str] | None:
    """`(kind, name)` of `<prefix>/inbox/<kind>/<name>`, or None for a key that is not a file in a known folder."""
    rest = key.removeprefix(f"{prefix}/inbox/")
    kind, _, name = rest.partition("/")
    return (kind, name) if kind in KINDS and name and not name.endswith("/") else None


async def handle(tenant: str, kind: str, name: str, raw: bytes) -> Outcome:
    if len(raw) > MAX_BYTES:
        return _refusal("File", name, f"the file is {len(raw)} bytes; the drop folder takes up to {MAX_BYTES}.")
    return await _HANDLERS[kind](tenant, name, raw)


async def _move(key: str, prefix: str, kind: str, name: str, raw: bytes, outcome: Outcome, now: datetime) -> None:
    store = storage.object_store.get()
    target = f"{prefix}/{'refused' if outcome.refused else 'done'}/{kind}/{now.strftime('%Y%m%dT%H%M%S')}-{name}"
    # The store's calls block on a network round trip, so they run off the loop. The delete is last: a crash before it leaves the file to be handled again, which is harmless.
    await asyncio.to_thread(store.upload_bytes, target, raw)
    await asyncio.to_thread(store.upload_bytes, f"{target}.txt", (outcome.detail or "ok").encode(), "text/plain")
    await asyncio.to_thread(store.delete_object, key)


async def _tell(tenant: str, outcome: Outcome) -> None:
    if outcome.notice:
        await team_channel.get().post(CHANNEL, outcome.notice, tenant=tenant, domain=DOMAIN, severity=outcome.severity)


async def _not_started(tenant: str, playbook: str, why: str) -> None:
    """The notice said a check was started and it was not: a log line next to that claim is how a stack set up without the service account's login ran for hours with the statement's
    findings told and no check behind them (found walking docs/DEMO.md). Counts and a cause only, as every finance notice."""
    text = (
        f"The {playbook.replace('-', ' ')} run was NOT started: {why} The file was read and stored and what it found is above; "
        "ask in chat for today's worklist to get the same check by hand."
    )
    await team_channel.get().post(CHANNEL, text, tenant=tenant, domain=DOMAIN, severity="critical")


async def _start(tenant: str, starter: RunStarter | None, outcome: Outcome) -> None:
    if outcome.run is None or starter is None:
        return
    playbook, ref = outcome.run
    try:
        result = await starter.start(domain=DOMAIN, playbook=playbook, ref=ref, labels=(), autonomous=False)  # every hold waits for an approver: no autonomy is asked
    except SignInRefusedError:
        logger.warning("finance_drop_signin_refused", extra={"playbook": playbook})
        await _not_started(tenant, playbook, "the service account could not sign in (this container has no MAIL_WATCH_USERNAME and MAIL_WATCH_PASSWORD, or they are wrong; `make finance-jobs-login` sets them).")
        return
    except Exception as exc:  # noqa: BLE001 - the file is already stored and told: a run that cannot start (the front door is down) must not turn it into a failed file and a retry. The team is told it was not started.
        logger.warning("finance_drop_run_not_started", extra={"playbook": playbook, "error_class": type(exc).__name__})
        await _not_started(tenant, playbook, f"the front door did not take the request ({type(exc).__name__}).")
        return
    logger.info("finance_drop_run", extra={"playbook": playbook, "ref": ref, "outcome": result})


async def process_inbox(tenant: str, *, attempts: dict[str, int], now: datetime | None = None, starter: RunStarter | None = None) -> int:
    """Handles every file waiting in the inbox once and returns how many it moved. `starter` is given by a test; otherwise a run is started through the front door as the service account."""
    prefix = settings.finance_drop_prefix.strip("/")
    store = storage.object_store.get()
    keys = sorted(await asyncio.to_thread(store.list_keys, f"{prefix}/inbox/"))
    if not keys:
        return 0
    if starter is not None:
        return await _process(keys, prefix, tenant, attempts, now or datetime.now(UTC), starter)
    async with make_http_client() as http:
        return await _process(keys, prefix, tenant, attempts, now or datetime.now(UTC), ApiRunStarter(http))


async def _process(keys: list[str], prefix: str, tenant: str, attempts: dict[str, int], now: datetime, starter: RunStarter) -> int:
    store = storage.object_store.get()
    moved = 0
    for key in keys:
        if attempts.get(key) == STUCK:
            continue
        found = locate(key, prefix)
        raw = b"" if found is None else await asyncio.to_thread(store.download_bytes, key)
        kind, name = found or ("unknown", key.removeprefix(f"{prefix}/inbox/"))
        try:
            if found is None:
                outcome = _refusal("File", name, f"a file goes under inbox/<kind>/ with kind one of {', '.join(KINDS)}.")
            else:
                outcome = await handle(tenant, kind, name, raw)
            await _tell(tenant, outcome)
            await _start(tenant, starter, outcome)
        except Exception as exc:  # noqa: BLE001 - a failure that is not the file's (the database, the store) must not stop the other files: it is counted, and the file is tried again
            attempts[key] = attempts.get(key, 0) + 1
            metrics.agent_finance_drop_files_total.labels(kind=kind, outcome="failed").inc()
            logger.warning("finance_drop_failed", extra={"kind": kind, "error_class": type(exc).__name__, "attempt": attempts[key]})
            if attempts[key] < MAX_ATTEMPTS:
                continue
            outcome = _refusal("File", name, f"it could not be processed after {MAX_ATTEMPTS} tries ({type(exc).__name__}); put it back when the cause is fixed.")
        attempts.pop(key, None)
        await _move(key, prefix, kind, name, raw, outcome, now)
        if key in await asyncio.to_thread(store.list_keys, key):  # the delete is best effort: if the file is still there it would be moved again at every tick
            attempts[key] = STUCK
            metrics.agent_finance_drop_files_total.labels(kind=kind, outcome="failed").inc()
            logger.warning("finance_drop_not_removed", extra={"kind": kind})
        metrics.agent_finance_drop_files_total.labels(kind=kind, outcome="refused" if outcome.refused else "done").inc()
        moved += 1
    return moved
