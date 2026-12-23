"""The payment-control assistant's system of record: vendors, ERP invoices, cleaned bank lines and the rows that could not be read, and the holds a person approved it to record.

Every method takes the tenant (the caller's `SecurityCtx`, never the model's) and the adapter scopes its statement by it. The agent only reads the ledger. Two things write it,
both the loader's (a script, later an ERP integration): `import_ledger` adds what is new and deletes nothing, so running it twice leaves the same rows (Principle IV), and
`replace_ledger` swaps a tenant's whole ledger, a development tool that refuses to orphan an open action. The agent's one write is `ActionStore.record_action`, below. The
Postgres adapter of both is `app/domains/finance/store.py`.
"""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from app.domains.finance.rules.callback import Callback, Contact
from app.domains.finance.rules.payment_run import LeftOut, RunLine
from app.domains.finance.rules.payment_screen import BatchLine, KnownAccount
from app.domains.finance.rules.reconciliation import BankLine, Invoice
from app.domains.finance.rules.statements import Statement
from app.ports.slot import Slot


@dataclass(frozen=True)
class ImportResult:
    """What one import did. It deletes nothing: a bank line already there is kept (a bank does not rewrite a posted line), an invoice already there is updated (the ERP owns it)."""

    lines_added: int
    lines_unchanged: int
    lines_conflicting: tuple[str, ...]  # same id, different content: kept as it was, reported so a person looks
    invoices_added: int
    invoices_unchanged: int
    invoices_changed: tuple[str, ...]  # same id, different content: updated to what the ERP now says
    actions_to_recheck: tuple[int, ...]  # open actions on an invoice that just changed: what they recorded may no longer be true


class LedgerInUseError(ValueError):
    """A replacement would delete a row an open action points at; the message names the actions."""


class StatementRefusedError(ValueError):
    """A statement that does not add up, or contradicts the one already on file; the message says how."""


class LedgerFileRefusedError(ValueError):
    """An invoice file that must not go in as it is (a vendor entered twice, or `--strict` with a row unread); the message says why. Nothing was stored."""


class PeriodUnresolvedError(ValueError):
    """The period a figure was asked for cannot be settled: the ledger has no lines, a range was half given, or it lies outside every line. The message is for the person."""


class LedgerStore(Protocol):
    async def vendor_names(self, tenant: str) -> dict[str, list[str]]: ...

    async def invoices(self, tenant: str) -> list[Invoice]: ...

    async def bank_lines(self, tenant: str, until: date) -> list[BankLine]:
        """Every line posted on or before `until`, oldest first: a payment's meaning depends on the ones before it (a second payment of an invoice is a duplicate)."""
        ...

    async def rejected_rows(self, tenant: str) -> list[tuple[str, str, str]]:
        """`(row id, source, why)` for each row the loader could not read."""
        ...

    async def import_ledger(
        self,
        tenant: str,
        vendors: Mapping[str, Sequence[str]],
        invoices: Sequence[Invoice],
        lines: Sequence[BankLine],
        rejected: Sequence[tuple[str, str, str]],
    ) -> ImportResult:
        """Adds what is new, deletes nothing, and is idempotent on the ids: a bank line is keyed by the bank's own id, an invoice by the ERP's."""
        ...

    async def import_statement(self, tenant: str, statement: Statement, lines: Sequence[BankLine]) -> ImportResult:
        """A statement's lines and its balances, together or not at all (the caller has checked they add up). Raises `StatementRefusedError` when another statement for the same
        account and last day is already on file."""
        ...

    async def statements(self, tenant: str) -> list[Statement]: ...

    async def bank_line_span(self, tenant: str) -> tuple[date, date] | None:
        """The first and last day any bank line is dated, or None for an empty ledger: what a period is checked against before a figure is given for it."""
        ...

    async def replace_ledger(
        self,
        tenant: str,
        vendors: Mapping[str, Sequence[str]],
        invoices: Sequence[Invoice],
        lines: Sequence[BankLine],
        rejected: Sequence[tuple[str, str, str]],
    ) -> None:
        """The tenant's whole ledger, replaced. Raises `LedgerInUseError` (and changes nothing) when an open hold points at an invoice the new ledger lacks."""
        ...


ledger_store: Slot[LedgerStore] = Slot("ledger_store", LedgerStore)


@dataclass(frozen=True)
class PendingAction:
    id: int
    kind: str  # hold_payment, the one kind
    invoice_id: str
    reason: str
    amount: Decimal
    currency: str
    proposed_by: str
    created_at: datetime | None = None
    evidence: str | None = None  # what backs a claim the rules cannot re-derive: `mail:<id>` for a bank-details hold
    status: str = "open"  # `open` or `released`; `open_actions` returns only the first
    released_by: str | None = None
    released_at: datetime | None = None
    release_reason: str | None = None


class ActionStore(Protocol):
    """What a person approved the assistant to record, waiting for the system that carries it out (`fin_pending_actions`). The only writes this module's agent makes."""

    async def record_action(
        self,
        tenant: str,
        proposed_by: str,
        kind: str,
        invoice_id: str,
        reason: str,
        amount: Decimal,
        currency: str,
        idempotency_key: str,
        tool_call_id: str,
        evidence: str | None = None,
    ) -> tuple[int, bool]:
        """`(id, created)`. Exactly once at the row: a repeated `tool_call_id` or `idempotency_key` inserts nothing and returns the row already there, `created` False."""
        ...

    async def open_actions(self, tenant: str, kind: str | None = None) -> list[PendingAction]: ...

    async def holds_on(self, tenant: str, invoice_id: str) -> list[PendingAction]:
        """Every hold ever recorded on the invoice, open or released, oldest first, with who released it and why: what an evidence record is made of."""
        ...

    async def release_holds(self, tenant: str, invoice_id: str, released_by: str, reason: str) -> list[int]:
        """Lifts every open hold on the invoice and returns their ids; none open is `[]`. Naturally idempotent (only an open hold changes, and it changes once), and the released hold gives
        up its idempotency key so the invoice can be held again."""
        ...

    async def holds_proposed_since(self, tenant: str, principal: str, since: datetime) -> int:
        """How many holds `principal` proposed since `since`, released or not: what a runaway proposer is counted by."""
        ...


action_store: Slot[ActionStore] = Slot("action_store", ActionStore)


@dataclass(frozen=True)
class StoredBatch:
    id: str  # the digest of the lines (`payment_screen.batch_digest`)
    submitted_by: str
    submitted_at: datetime | None
    lines: tuple[BatchLine, ...]
    unread: tuple[tuple[str, str], ...]


class PaymentScreenStore(Protocol):
    """What the payment-batch screen reads and what a person keeps for it: the accounts each vendor is paid on, and the batches submitted for the team (postgres-init/45-finance-payment-screen.sql).

    The screen itself writes nothing. These writes are a person's (an operator command), never a tool's: no agent tool changes where a vendor is paid."""

    async def known_accounts(self, tenant: str) -> dict[str, list[KnownAccount]]: ...

    async def import_accounts(self, tenant: str, rows: Sequence[tuple[str, str, date | None]]) -> int:
        """`(vendor, normalized account, last paid day)` rows: adds an account the vendor does not have, and moves `last_paid` forward, never back. Returns how many accounts were new."""
        ...

    async def verify_account(self, tenant: str, vendor: str, account: str, verified_by: str, on: date) -> bool:
        """A person confirmed this account with the vendor. Adds it when the vendor did not have it; True when it was new."""
        ...

    async def record_batch(self, tenant: str, batch: StoredBatch) -> bool:
        """Keeps a submitted batch under its digest; the same file again is the same row. True when it was new."""
        ...

    async def batch(self, tenant: str, batch_id: str) -> StoredBatch | None: ...


payment_screen_store: Slot[PaymentScreenStore] = Slot("payment_screen_store", PaymentScreenStore)


@dataclass(frozen=True)
class ContactImport:
    """What loading a vendor file's phones and emails did. `changed` lists `(vendor, kind)` for a vendor that already had a contact of that kind and now has another: a number or an address
    that moved, which is the first step of a bank-change fraud and worth a person's look. The first load of a tenant is the baseline and changes nothing."""

    added: int
    changed: tuple[tuple[str, str], ...]
    baseline: bool  # this was the tenant's first load of vendor contacts


class CallbackStore(Protocol):
    """The phone numbers a callback may go to, and the callbacks people recorded (postgres-init/47-finance-callbacks.sql, docs/TOOL_PATTERNS.md 196). The agent writes only a callback, through
    `record_callback`, after a person approves; the contacts come from the ERP's vendor list and are a person's to load."""

    async def contacts(self, tenant: str, vendor: str) -> list[Contact]: ...

    async def import_contacts(self, tenant: str, vendor_contacts: Mapping[str, Sequence[tuple[str, str]]], now: datetime) -> ContactImport:
        """`vendor -> [(kind, value)]`. Adds what is new with `first_seen` `now` and deletes nothing, so a rerun adds nothing. The first load of a tenant is its baseline."""
        ...

    async def record_callback(
        self, tenant: str, mail_id: str, vendor: str, callback: Callback, idempotency_key: str, tool_call_id: str
    ) -> tuple[int, bool]:
        """`(id, created)`. Exactly once at the row: a repeated `tool_call_id` or `idempotency_key` inserts nothing and returns the row already there, `created` False."""
        ...

    async def callbacks(self, tenant: str, mail_id: str) -> list[Callback]:
        """Every callback recorded for the email, oldest first."""
        ...


callback_store: Slot[CallbackStore] = Slot("callback_store", CallbackStore)


@dataclass(frozen=True)
class StoredRun:
    id: str  # the digest of the payments in the file (`payment_run.run_id`)
    prepared_by: str
    prepared_at: datetime
    execute_on: date
    file_key: str  # where the bank file was put in the object store
    lines: tuple[RunLine, ...]
    left_out: tuple[LeftOut, ...]


class PaymentRunStore(Protocol):
    """The bank files the module prepared and what each pays (postgres-init/48-finance-payment-runs.sql, docs/TOOL_PATTERNS.md 198). Written only by `prepare_run`, after a person approved the tool."""

    async def record_run(self, tenant: str, run: StoredRun) -> bool:
        """Keeps a run under its digest; the same set of payments is the same row. True when it was new."""
        ...

    async def in_flight(self, tenant: str, since: datetime) -> dict[str, str]:
        """`invoice id -> the run` for every invoice in a run prepared at or after `since`: what is still waiting for the bank."""
        ...

    async def run(self, tenant: str, run_id: str) -> StoredRun | None: ...

    async def latest_run(self, tenant: str) -> StoredRun | None:
        """The run most recently prepared, with its lines and what it left out: what the team's overview shows as "the last run". None before the first."""
        ...

    async def runs_between(self, tenant: str, first: date, last: date) -> list[StoredRun]:
        """Every run asking the bank to execute on a day from `first` to `last`, oldest first, with its lines: what a statement for those days is traced back to."""
        ...


payment_run_store: Slot[PaymentRunStore] = Slot("payment_run_store", PaymentRunStore)

