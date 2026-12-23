"""The finance module's published use cases: what the tools and, from outside the module, the loader and the nightly run call.

`reconcile_period` is the one place the ledger and the pure rules (`app/domains/finance/rules/reconciliation.py`) meet: it reads the tenant's ledger through the port and decides every
line up to the period's end, because a payment's meaning depends on the ones before it, and reports the ones inside the period. It writes nothing.

`hold_payment` and `release_hold` are the agent's writes, and they record, they do not execute: each re-derives the claim from the same rules before it writes (the model
names an invoice; what the rules did with it, and the amount, are not its to say), and each runs only after a person approved the tool call (Principle II). The idempotency
key is built here from the kind and the invoice, so the same decision lands once however many times it is proposed (Principle IV).

`resolve_period` is how a choice leaves the model: the period a figure is given for is the one the person named, checked against what the ledger holds, or else the month so far (the
latest month the bank lines reach, to the last line), which is what a daily check asks about. The model never picks a year. The holds export (`holds_csv`) is what the payment run reads.
"""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from app.core.config import settings
from app.core.system_runs import valid_ref
from app.domains.finance import (
    callbacks as callbacks,  # the module too: a tool reads its constants (NOTE_MAX)
)
from app.domains.finance import overview as overview_rows
from app.domains.finance.callbacks import (
    CallbackOutcome as CallbackOutcome,  # the callback (pattern 196), published here with the other use cases
)
from app.domains.finance.callbacks import hold_notes as hold_notes
from app.domains.finance.callbacks import (
    import_vendor_contacts as import_vendor_contacts,
)
from app.domains.finance.callbacks import record_callback as record_callback
from app.domains.finance.export import HoldRow, holds_csv
from app.domains.finance.hold_evidence import (
    hold_evidence as hold_evidence,  # the evidence record of a hold, as a page, a CSV or lines (pattern 196)
)
from app.domains.finance.hold_evidence import open_records
from app.domains.finance.ledger_import import (
    LedgerFileCheck as LedgerFileCheck,  # an invoice file (pattern 192), read and checked before it is stored
)
from app.domains.finance.ledger_import import (
    check_invoice_file as check_invoice_file,
)
from app.domains.finance.payment_run import (
    RunOutcome as RunOutcome,  # the payment run (pattern 198), published here with the other use cases
)
from app.domains.finance.payment_run import prepare_run as prepare_run
from app.domains.finance.ports import (
    ContactImport,
    ImportResult,
    LedgerFileRefusedError,
    PendingAction,
    PeriodUnresolvedError,
    StatementRefusedError,
    action_store,
    ledger_store,
    payment_run_store,
)
from app.domains.finance.references import resolve_invoice
from app.domains.finance.rules.ledger_files import InvoiceOptions, read_vendor_file
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Decision,
    Invoice,
    InvoiceKind,
    Outcome,
    VendorDirectory,
    find_duplicate_invoices,
    invoice_states,
    reconcile,
)
from app.domains.finance.rules.statement_files import CsvOptions
from app.domains.finance.rules.statements import (
    Statement,
    chain_gaps,
    statement_refusal,
)
from app.domains.finance.run_trace import (
    Traced as Traced,  # the statement traced back to the runs (pattern 199)
)
from app.domains.finance.run_trace import trace_period as trace_period
from app.domains.finance.screen_report import (
    notice_text as notice_text,  # published with the screen's use cases: what a job tells the team
)
from app.domains.finance.screen_report import report as report
from app.domains.finance.screening import (
    import_vendor_accounts as import_vendor_accounts,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import list_accounts as list_accounts
from app.domains.finance.screening import (
    record_paid as record_paid,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import (
    screen_file as screen_file,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import (
    screen_lines as screen_lines,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import (
    screen_stored as screen_stored,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import (
    submit_batch as submit_batch,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.screening import (
    verify_vendor_account as verify_vendor_account,  # the payment-batch screen (pattern 190), published here with the other use cases
)
from app.domains.finance.statement_import import (
    CheckedStatement as CheckedStatement,  # a statement file (pattern 191), read and checked before it is stored
)
from app.domains.finance.statement_import import FileCheck as FileCheck
from app.domains.finance.statement_import import (
    check_statement_file as check_statement_file,
)
from app.ports.outbound import mail


@dataclass(frozen=True)
class PeriodResult:
    start: date
    end: date
    decisions: tuple[Decision, ...]  # the lines posted inside the period, in posting order
    lines: Mapping[str, BankLine]  # every line up to `end`, by id
    all_decisions: tuple[Decision, ...]  # every line up to `end`: what an invoice's balance is read from
    invoices: tuple[Invoice, ...]
    vendors: VendorDirectory
    rejected: tuple[tuple[str, str, str], ...]  # not dated: a row that could not be read has no day

    def in_period(self, outcome: Outcome | None = None) -> list[Decision]:
        return [d for d in self.decisions if outcome is None or d.outcome == outcome]

    def duplicate_invoices(self) -> list[tuple[Invoice, ...]]:
        return find_duplicate_invoices(self.invoices)


async def reconcile_period(tenant: str, start: date, end: date) -> PeriodResult:
    store = ledger_store.get()
    vendors = VendorDirectory(await store.vendor_names(tenant))
    invoices = await store.invoices(tenant)
    lines = await store.bank_lines(tenant, end)
    decided = reconcile(lines, invoices, vendors)
    by_id = {ln.id: ln for ln in lines}
    inside = tuple(d for d in decided if start <= by_id[d.line_id].posted <= end)
    return PeriodResult(start, end, inside, by_id, tuple(decided), tuple(invoices), vendors, tuple(await store.rejected_rows(tenant)))


def amount_by_currency(result: PeriodResult, decisions: Sequence[Decision]) -> dict[str, Decimal]:
    """The lines' amounts added up per currency, here and not by the model: amounts in two currencies are never added together."""
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for d in decisions:
        line = result.lines[d.line_id]
        totals[line.currency] += line.amount
    return dict(sorted(totals.items()))


def invoice_balances(result: PeriodResult) -> dict[str, tuple[str, Decimal]]:
    """`invoice id -> (settled | partial | open, still owed)` after every line up to the period's end."""
    return invoice_states(result.all_decisions, result.invoices)


async def import_ledger(
    tenant: str,
    vendors: Mapping[str, Sequence[str]],
    invoices: Sequence[Invoice],
    lines: Sequence[BankLine],
    rejected: Sequence[tuple[str, str, str]],
) -> ImportResult:
    """The way a real statement or ERP export comes in: it adds what is new and deletes nothing, so a rerun, or an export that overlaps the last one, adds nothing twice and an
    open action never loses the row it points at. An alias already stored under one vendor and now offered under another is refused, as inside one batch (`VendorDirectory`)."""
    store = ledger_store.get()
    merged = {vendor: list(names) for vendor, names in (await store.vendor_names(tenant)).items()}
    for vendor, names in vendors.items():
        merged.setdefault(vendor, []).extend(name for name in names if name not in merged[vendor])
    VendorDirectory(merged)
    return await store.import_ledger(tenant, vendors, invoices, lines, rejected)


@dataclass(frozen=True)
class VendorFileResult:
    vendors: int
    contacts: ContactImport
    held: tuple[str, ...] = ()  # vendors whose phone or email just moved and that have a hold for changed bank details still open: the sequence's second order (pattern 196)


async def import_vendor_file(tenant: str, name: str, raw: bytes) -> VendorFileResult:
    """The ERP's vendor list on its own: the names a bank may print for each vendor (added, never moved to another vendor, as `import_ledger` does) and the phones and emails a callback may use
    (`callbacks.import_vendor_contacts`). Raises `LedgerFileError`, a `ValueError`, for a file with no vendor column."""
    vendors = read_vendor_file(name, raw)
    await import_ledger(tenant, vendors, [], [], [])
    contacts = await callbacks.import_vendor_contacts(tenant, name, raw)
    return VendorFileResult(len(vendors), contacts, await callbacks.vendors_held_for_bank_change(tenant, (vendor for vendor, _ in contacts.changed)))


async def import_statement(
    tenant: str, statement: Statement, lines: Sequence[BankLine], unreadable: Sequence[tuple[str, str, str]] = ()
) -> ImportResult:
    """A bank statement comes in only if its lines explain its balances exactly (`statement_refusal`: opening plus the lines' movement equals closing, every line on its account,
    currency and days, no row that could not be read). One that does not is refused whole, with the reason, and nothing is stored: a month reconciled on a file with a line missing
    is reconciled on sand. The lines then go in as `import_ledger`'s do (idempotent on the bank's ids), with the statement's balances kept as the proof it was checked."""
    reason = statement_refusal(statement, lines, len(unreadable))
    if reason is not None:
        raise StatementRefusedError(reason)
    return await ledger_store.get().import_statement(tenant, statement, lines)


async def import_statement_file(
    tenant: str, name: str, raw: bytes, accounts: Mapping[str, str] | None = None, csv_options: CsvOptions | None = None
) -> tuple[FileCheck, list[ImportResult]]:
    """A statement file goes in only when every statement in it foots (`check_statement_file`): one that does not sends the whole file back and nothing is stored. The statements are then
    stored one after the other, each atomically; a refusal by the store part-way (a different statement already on file for the account and day) says how many
    went in first, and importing the file again is harmless because a line is keyed by the bank's own id."""
    check = check_statement_file(name, raw, accounts, csv_options)
    if not check.ok:
        raise StatementRefusedError("; ".join(check.refusals()))
    results: list[ImportResult] = []
    for done, checked in enumerate(check.statements):
        try:
            results.append(await import_statement(tenant, checked.statement, list(checked.lines)))
        except StatementRefusedError as exc:
            raise type(exc)(f"{exc} ({done} of {len(check.statements)} statements in the file were stored before this one; importing the file again is harmless)") from None
    on_file = chain_gaps(await ledger_store.get().statements(tenant))  # against every statement on file, not only this file's: a month imported out of order joins up once its neighbours are in
    return replace(check, gaps=tuple(on_file)), results


async def import_invoice_file(
    tenant: str,
    name: str,
    raw: bytes,
    vendors_name: str | None = None,
    vendors_raw: bytes | None = None,
    options: InvoiceOptions | None = None,
    *,
    strict: bool = False,
) -> tuple[LedgerFileCheck, ImportResult]:
    """The ERP's invoices come in as `import_ledger`'s do: what is new is added, one that arrives again changed is updated (the ERP owns it, and the open actions on it are listed to be rechecked),
    nothing is deleted, and a bill left out of the next export stays. A row that cannot be read is stored as excluded under `<file>#row<N>`, so a later reconciliation says a bill is missing
    from the books instead of only seeming to have no invoice for a payment. Raises `LedgerFileRefusedError` and stores nothing for a vendor entered twice (or, with `strict`, any unread row)."""
    check = check_invoice_file(name, raw, vendors_name, vendors_raw, options, strict=strict)
    if check.refusal:
        raise LedgerFileRefusedError(check.refusal)
    rejected = [(f"{name}#row{n}", name, why) for n, why in check.file.unread]
    result = await import_ledger(tenant, check.vendors, check.file.invoices, [], rejected)
    if vendors_raw is not None:
        await callbacks.import_vendor_contacts(tenant, vendors_name or "the vendor file", vendors_raw)  # the vendor file's phones are where a callback may go (pattern 196)
    return check, result


@dataclass(frozen=True)
class ResolvedPeriod:
    start: date
    end: date
    how: str  # in words, and shown with every figure: a person sees which period the answer is about and why

    def line(self) -> str:
        return f"Period: {self.start} to {self.end} ({self.how})."


async def resolve_period(tenant: str, start: date | None, end: date | None) -> ResolvedPeriod:
    """The period a figure is given for, decided here and not by the model. Named in the request: used as given, but only when the ledger has bank lines inside it (a period outside every line
    would answer zero with a straight face, which is how a model that guessed the year goes unnoticed). Not named: the month so far, from the first of the month of the latest bank line to
    that line, because the question asked every day is "where do we stand now". Raises `PeriodUnresolvedError` with what a person can act on."""
    store = ledger_store.get()
    span = await store.bank_line_span(tenant)
    if span is None:
        raise PeriodUnresolvedError("The ledger holds no bank lines for this tenant yet, so there is no period to report on.")
    if (start is None) != (end is None):
        raise PeriodUnresolvedError("Give both the first and the last day of the period, or neither: with neither, the month so far is used.")
    if start is not None and end is not None:
        if end < span[0] or start > span[1]:
            raise PeriodUnresolvedError(
                f"The ledger holds bank lines from {span[0]} to {span[1]}; nothing is dated between {start} and {end}, so a figure for it would be zero by construction. "
                "Name a period inside that range, or none for the month so far."
            )
        return ResolvedPeriod(start, end, "the days given in the request; the ledger has bank lines inside them")
    last = span[1]
    return ResolvedPeriod(last.replace(day=1), last, f"the month so far: no period was named, and the latest bank line is dated {last}")


async def load_ledger(
    tenant: str,
    vendors: Mapping[str, Sequence[str]],
    invoices: Sequence[Invoice],
    lines: Sequence[BankLine],
    rejected: Sequence[tuple[str, str, str]],
) -> None:
    """The development loader's way in: the tenant's ledger is replaced whole, so a rerun leaves the same rows. Refused while an open action points at a row the new ledger lacks
    (`LedgerInUseError`); real data comes in through `import_ledger`."""
    VendorDirectory(vendors)  # an alias listed under two vendors is refused here, not found by a wrong match later
    await ledger_store.get().replace_ledger(tenant, vendors, invoices, lines, rejected)


class ActionKind(StrEnum):
    HOLD_PAYMENT = "hold_payment"


HOLD_REASONS = ("likely_duplicate", "bank_details_changed")
VENDOR_MAIL_CATEGORIES = ("vendor_bank_change", "vendor_billing")  # the second only because the question playbook hands a message that turns out to ask for a change over to the first (SKILL.md, step 2)


@dataclass(frozen=True)
class ActionOutcome:
    status: Literal["recorded", "already_recorded", "refused"]
    why: str = ""  # a refusal's reason, in words a person can act on; never text copied from a bank row
    action_id: int | None = None
    invoice: Invoice | None = None
    amount: Decimal | None = None  # what the action covers, from the ledger, never from the model
    sequence: str = ""  # a bank-details hold whose vendor's phone or email moved around the email: what the person needs to do (pattern 196); empty otherwise
    sequence_notice: str = ""  # the same, as the team channel is told: counts only
    callback_numbers: str = ""  # a bank-details hold's numbers to phone, from the vendor's own list (never the email's), or why there are none; empty for any other hold


def idempotency_key(kind: str, invoice_id: str) -> str:
    """A hold is one per invoice whatever its reason."""
    return f"{kind}:{invoice_id}"


def _refused(why: str) -> ActionOutcome:
    return ActionOutcome("refused", why=why)


async def _record(
    tenant: str,
    principal: str,
    kind: ActionKind,
    invoice: Invoice,
    reason: str,
    amount: Decimal,
    tool_call_id: str,
    evidence: str | None = None,
) -> ActionOutcome:
    key = idempotency_key(kind.value, invoice.id)
    action_id, created = await action_store.get().record_action(tenant, principal, kind.value, invoice.id, reason, amount, invoice.currency, key, tool_call_id, evidence)
    return ActionOutcome("recorded" if created else "already_recorded", action_id=action_id, invoice=invoice, amount=amount)


async def _bank_change_evidence(tenant: str, mail_id: str | None) -> tuple[str | None, str | None]:
    """`(evidence, refusal)`. A claim that a vendor changed its bank details is not something the rules can re-derive, so it is backed by the vendor's email in the team mailbox: it must
    exist for this tenant and be a vendor's mail: filed as a bank change, or as billing when the question playbook found the change in it and handed over to the bank-change one.
    The model supplies a reference, never a reason it has made up."""
    ref = (mail_id or "").strip()
    if not ref or not valid_ref(ref):
        return None, (
            "A hold for changed bank details needs the vendor's email, by the reference the mail run gave (mail_id): nothing else shows the vendor asked. "
            "Without one, hold the invoice in the ERP, or have the email filed in the team mailbox first."
        )
    item = await mail.mail_store.get().item(tenant, ref)
    if item is None:
        return None, f"There is no mail item {ref} in this tenant's mailbox."
    if item.category not in VENDOR_MAIL_CATEGORIES:
        return None, f"Mail item {ref} is filed as {item.category or 'uncategorised'}, not a vendor's email, so it does not show a vendor asking to be paid elsewhere."
    return f"mail:{ref}", None


async def _over_hold_cap(tenant: str, principal: str, invoice_id: str) -> str | None:
    """A refusal when this person has proposed `finance_max_holds_per_day` holds in the last 24 hours. A hold already open on this invoice is not new, so a replay is never refused by it."""
    if any(a.invoice_id == invoice_id for a in await open_actions(tenant, ActionKind.HOLD_PAYMENT.value)):
        return None
    limit = settings.finance_max_holds_per_day
    count = await action_store.get().holds_proposed_since(tenant, principal, datetime.now(UTC) - timedelta(hours=24))
    if count < limit:
        return None
    return (
        f"{count} holds were proposed in the last 24 hours and the limit is {limit}: each one stops a vendor being paid, so a person should look at them before more are added. "
        "Review the open holds with list_pending_actions, or raise FINANCE_MAX_HOLDS_PER_DAY."
    )


async def hold_payment(tenant: str, principal: str, invoice_id: str, reason: str, tool_call_id: str, mail_id: str | None = None) -> ActionOutcome:
    """Records that an invoice must not be paid yet. A hold only blocks. `likely_duplicate` needs the rules to see the invoice as a later copy of another; the lowest-numbered
    entry of a group is the original and is never held for that reason. `bank_details_changed` needs the vendor's email (`mail_id`), kept as the hold's evidence. A person who proposes
    more than `finance_max_holds_per_day` in a day is refused: a runaway model, or one that was fed a hostile message, would otherwise stop every vendor's payment."""
    if reason not in HOLD_REASONS:
        return _refused(f"A hold's reason is one of {', '.join(HOLD_REASONS)}.")
    today = datetime.now(UTC).date()
    result = await reconcile_period(tenant, today, today)
    invoice, why = resolve_invoice(result.invoices, invoice_id)
    if invoice is None:
        return _refused(why or f"There is no invoice {invoice_id} in this tenant's ledger.")
    invoice_id = invoice.id  # the ledger's id, whichever way it was named: every check and the row below use it
    if invoice.kind is InvoiceKind.CREDIT_NOTE:
        return _refused(f"{invoice_id} is a credit note, not a bill: there is nothing to pay on it, so a hold would block nothing.")
    state, owed = invoice_balances(result)[invoice_id]
    if state == "settled":
        return _refused(f"Invoice {invoice_id} is already settled, so a hold would block nothing; if it was paid twice, find_duplicate_payments shows it.")
    if reason == "likely_duplicate":
        group = next((g for g in result.duplicate_invoices() if any(i.id == invoice_id for i in g)), None)
        if group is None:
            return _refused(f"The rules do not see invoice {invoice_id} as a copy of another invoice.")
        if group[0].id == invoice_id:
            return _refused(f"Invoice {invoice_id} is the original of its group; hold the later copies: {', '.join(i.id for i in group[1:])}.")
    evidence = None
    if reason == "bank_details_changed":
        evidence, why = await _bank_change_evidence(tenant, mail_id)
        if why is not None:
            return _refused(why)
    capped = await _over_hold_cap(tenant, principal, invoice_id)
    if capped is not None:
        return _refused(capped)
    recorded = await _record(tenant, principal, ActionKind.HOLD_PAYMENT, invoice, reason, owed, tool_call_id, evidence)
    if recorded.status != "recorded" or mail_id is None or evidence is None:
        return recorded  # a replay was told the first time
    recorded = replace(recorded, callback_numbers=await callbacks.bank_change_numbers(tenant, invoice_id, mail_id.strip()))
    sequence = await callbacks.bank_change_sequence(tenant, invoice_id, mail_id.strip())
    if not sequence.found:
        return recorded
    return replace(recorded, sequence=callbacks.describe_sequence(sequence), sequence_notice=callbacks.sequence_notice(sequence))


RELEASE_REASON_MAX = 300


async def ledger_id(tenant: str, ref: str) -> str:
    """The ledger's id of the invoice `ref` names (its id or its number), or `ref` as given when it names none or two: a refusal then says so in the words of the step that asked."""
    invoice, _why = resolve_invoice(await ledger_store.get().invoices(tenant), ref)
    return invoice.id if invoice is not None else ref.strip()


@dataclass(frozen=True)
class ReleaseOutcome:
    status: Literal["released", "refused"]
    why: str = ""
    action_ids: tuple[int, ...] = ()
    invoice_id: str = ""
    amount: Decimal | None = None
    currency: str = ""


async def release_hold(tenant: str, principal: str, invoice_id: str, why: str) -> ReleaseOutcome:
    """Lifts the hold on an invoice, so the next payment run can pay it. The model supplies the invoice and a sentence; that there is an open hold, and what it covered, are read from the
    store. Releasing pays nothing and is not a rule's to decide, so the person who approves the call is the check (Principle II); the sentence is kept with who released it, and the hold's
    idempotency key is freed so a later reason can hold the invoice again. A hold for changed bank details is lifted only after a confirmed callback recorded by another person
    (`callbacks.release_gate`, pattern 196): the person who approves the call is still a check, and no longer the only one."""
    note = " ".join(why.split())
    if not note:
        return ReleaseOutcome("refused", why="A release says why: the sentence is kept with the hold, so the next person knows what changed.")
    if len(note) > RELEASE_REASON_MAX:
        return ReleaseOutcome("refused", why=f"The reason is {len(note)} characters; keep it to {RELEASE_REASON_MAX}.")
    invoice_id = await ledger_id(tenant, invoice_id)
    holds = [a for a in await open_actions(tenant, ActionKind.HOLD_PAYMENT.value) if a.invoice_id == invoice_id]
    if not holds:
        return ReleaseOutcome("refused", why=f"There is no open hold on invoice {invoice_id}; list_pending_actions shows the holds that are open.")
    gate = await callbacks.release_gate(tenant, principal, holds)
    if gate is not None:
        return ReleaseOutcome("refused", why=gate)
    ids = await action_store.get().release_holds(tenant, invoice_id, principal, note)
    if not ids:
        return ReleaseOutcome("refused", why=f"The hold on invoice {invoice_id} was released by someone else a moment ago.")
    return ReleaseOutcome("released", action_ids=tuple(ids), invoice_id=invoice_id, amount=holds[0].amount, currency=holds[0].currency)


async def open_actions(tenant: str, kind: str | None = None) -> list[PendingAction]:
    """The open ones, oldest first; `kind` narrows to one kind."""
    return await action_store.get().open_actions(tenant, kind)


async def held_invoice_ids(tenant: str) -> frozenset[str]:
    """The invoices the payment run must skip: one id per open hold. The in-process read; `holds_csv` is the same set as a file for a run that is another system."""
    return frozenset(a.invoice_id for a in await open_actions(tenant, ActionKind.HOLD_PAYMENT.value))


async def holds_export(tenant: str) -> str:
    """The open holds as a CSV file for the payment run (`export.HOLDS_HEADER`), oldest first. It reads what a person approved and changes nothing."""
    by_id = {inv.id: inv for inv in await ledger_store.get().invoices(tenant)}
    rows = []
    for a in await open_actions(tenant, ActionKind.HOLD_PAYMENT.value):
        inv = by_id.get(a.invoice_id)
        rows.append(HoldRow(a.id, a.invoice_id, inv.number if inv else "", inv.vendor if inv else "", a.amount, a.currency, a.reason, a.evidence, a.proposed_by, a.created_at))
    return holds_csv(rows)


async def overview(tenant: str, now: datetime) -> overview_rows.Overview:
    """What the team looks at to know the control is working (pattern 202): the open holds, the last payment run and the month so far's bank lines traced to the runs. Reads only; each part
    is decided by the rule the agent's tools use, and a part with nothing behind it is None."""
    holds = overview_rows.hold_rows(await open_records(tenant), now)
    last_run = overview_rows.run_summary(await payment_run_store.get().latest_run(tenant))
    try:
        period = await resolve_period(tenant, None, None)
    except PeriodUnresolvedError:
        return overview_rows.Overview(now, holds, last_run, None)  # no bank line is loaded: nothing to trace yet
    traced = await trace_period(tenant, period.start, period.end)
    placed = await reconcile_period(tenant, period.start, period.end)
    return overview_rows.Overview(now, holds, last_run, overview_rows.bank_check(period, traced, placed))
