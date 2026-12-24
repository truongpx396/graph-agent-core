"""Fixed, parameterized queries against `fin_*` (postgres-init/39-finance-ledger.sql). No generated SQL; every statement names `tenant`; one pooled `appdata` connection, as
app/domains/sales/store.py. `async with get_connection()` is one transaction, so an import or a replacement either lands whole or leaves the old ledger."""
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.domains.finance.ports import (
    ContactImport,
    ImportResult,
    LedgerInUseError,
    PendingAction,
    StatementRefusedError,
    StoredBatch,
    StoredRun,
)
from app.domains.finance.rules.callback import Callback, Contact
from app.domains.finance.rules.payment_run import LeftOut, RunLine
from app.domains.finance.rules.payment_screen import BatchLine, KnownAccount
from app.domains.finance.rules.reconciliation import (
    BankLine,
    Direction,
    Invoice,
    InvoiceKind,
    same_bank_line,
)
from app.domains.finance.rules.statements import Statement
from app.platform.sql_store import get_connection


async def vendor_names(tenant: str) -> dict[str, list[str]]:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT vendor, name FROM fin_vendor_names WHERE tenant = %s ORDER BY vendor, name", [tenant])
        names: dict[str, list[str]] = defaultdict(list)
        for vendor, name in await cur.fetchall():
            names[vendor].append(name)
        return dict(names)


async def invoices(tenant: str) -> list[Invoice]:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id, vendor, number, amount, currency, kind, issued, due FROM fin_invoices WHERE tenant = %s ORDER BY id", [tenant])
        return [Invoice(id, vendor, number, Decimal(amount), currency, InvoiceKind(kind), issued, due) for id, vendor, number, amount, currency, kind, issued, due in await cur.fetchall()]


def _bank_line(row: Sequence[Any]) -> BankLine:
    return BankLine(row[0], row[1], Decimal(row[2]), row[3], row[4], row[5], Direction(row[6]), row[7], row[8])


async def bank_lines(tenant: str, until: date) -> list[BankLine]:
    sql = "SELECT id, posted, amount, currency, memo, counterparty, direction, account, counterparty_account FROM fin_bank_lines WHERE tenant = %s AND posted <= %s ORDER BY posted, id"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, until])
        return [_bank_line(row) for row in await cur.fetchall()]


async def bank_line_span(tenant: str) -> tuple[date, date] | None:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT min(posted), max(posted) FROM fin_bank_lines WHERE tenant = %s", [tenant])
        row = await cur.fetchone()
    return (row[0], row[1]) if row and row[0] is not None else None


async def rejected_rows(tenant: str) -> list[tuple[str, str, str]]:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id, source, reason FROM fin_rejected_rows WHERE tenant = %s ORDER BY id", [tenant])
        return [(id, source, reason) for id, source, reason in await cur.fetchall()]


async def _lock_ledger(conn: Any, tenant: str) -> None:
    """One writer per tenant at a time, to the end of the transaction: two imports of overlapping files cannot interleave, and a replacement's check of the open holds and its delete
    see the same rows."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('fin-ledger'), hashtext(%s))", [tenant])


async def _insert_lines(conn: Any, tenant: str, lines: Sequence[BankLine]) -> tuple[int, int, list[str]]:
    """`(added, unchanged, conflicting ids)`. A posted line is kept as it is (`DO NOTHING`): one that arrives again with different content is reported, never overwritten. The one thing a later
    file may add is the counterparty's account, on a line that has none (`same_bank_line`): an import from before the column, read again, is filled in rather than reported."""
    added, already_there = 0, []
    for ln in lines:
        cur = await conn.execute(
            "INSERT INTO fin_bank_lines (tenant, id, posted, amount, currency, memo, counterparty, direction, account, counterparty_account) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant, id) DO NOTHING RETURNING id",
            [tenant, ln.id, ln.posted, ln.amount, ln.currency, ln.memo, ln.counterparty, ln.direction.value, ln.account, ln.counterparty_account],
        )
        if await cur.fetchone() is None:
            already_there.append(ln)
        else:
            added += 1
    conflicting: list[str] = []
    if already_there:
        cur = await conn.execute(
            "SELECT id, posted, amount, currency, memo, counterparty, direction, account, counterparty_account FROM fin_bank_lines WHERE tenant = %s AND id = ANY(%s)",
            [tenant, [ln.id for ln in already_there]],
        )
        kept = {row[0]: _bank_line(row) for row in await cur.fetchall()}
        conflicting = [ln.id for ln in already_there if (old := kept.get(ln.id)) is None or not same_bank_line(old, ln)]
        for ln in already_there:
            if ln.counterparty_account and (old := kept.get(ln.id)) is not None and not old.counterparty_account and ln.id not in conflicting:
                await conn.execute("UPDATE fin_bank_lines SET counterparty_account = %s WHERE tenant = %s AND id = %s AND counterparty_account = ''", [ln.counterparty_account, tenant, ln.id])
    return added, len(already_there) - len(conflicting), conflicting


async def import_ledger(
    tenant: str,
    vendors: Mapping[str, Sequence[str]],
    invoices: Sequence[Invoice],
    lines: Sequence[BankLine],
    rejected: Sequence[tuple[str, str, str]],
) -> ImportResult:
    """Adds what is new and deletes nothing, so no open action can be orphaned. Idempotent on the ids (a retry or an overlapping export adds nothing twice): a bank line is
    keyed by the bank's own id and kept as it is (`DO NOTHING`; one that differs is reported, not overwritten), an invoice by the ERP's and updated when it differs, an alias
    never moves to another vendor."""
    async with get_connection() as conn:
        await _lock_ledger(conn, tenant)
        for vendor, names in vendors.items():
            for name in names:
                await conn.execute("INSERT INTO fin_vendor_names (tenant, vendor, name) VALUES (%s, %s, %s) ON CONFLICT (tenant, name) DO NOTHING", [tenant, vendor, name])
        invoices_added, invoices_unchanged, invoices_changed = 0, 0, []
        for inv in invoices:
            cur = await conn.execute(
                "INSERT INTO fin_invoices (tenant, id, vendor, number, amount, currency, kind, issued, due) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (tenant, id) DO UPDATE SET vendor = EXCLUDED.vendor, number = EXCLUDED.number, amount = EXCLUDED.amount, currency = EXCLUDED.currency, "
                "kind = EXCLUDED.kind, issued = EXCLUDED.issued, due = EXCLUDED.due "
                "WHERE (fin_invoices.vendor, fin_invoices.number, fin_invoices.amount, fin_invoices.currency, fin_invoices.kind, fin_invoices.issued, fin_invoices.due) "
                "IS DISTINCT FROM (EXCLUDED.vendor, EXCLUDED.number, EXCLUDED.amount, EXCLUDED.currency, EXCLUDED.kind, EXCLUDED.issued, EXCLUDED.due) "
                "RETURNING (xmax = 0)",  # xmax is 0 on a row this statement inserted, and not on one it updated; an unchanged row returns nothing
                [tenant, inv.id, inv.vendor, inv.number, inv.amount, inv.currency, inv.kind.value, inv.issued, inv.due],
            )
            row = await cur.fetchone()
            if row is None:
                invoices_unchanged += 1
            elif row[0]:
                invoices_added += 1
            else:
                invoices_changed.append(inv.id)
        lines_added, lines_unchanged, conflicting = await _insert_lines(conn, tenant, lines)
        await conn.execute("DELETE FROM fin_rejected_rows WHERE tenant = %s AND id = ANY(%s)", [tenant, [ln.id for ln in lines]])  # a row that now reads is no longer excluded
        for row_id, source, reason in rejected:
            await conn.execute(
                "INSERT INTO fin_rejected_rows (tenant, id, source, reason) VALUES (%s, %s, %s, %s) ON CONFLICT (tenant, id) DO UPDATE SET source = EXCLUDED.source, reason = EXCLUDED.reason",
                [tenant, row_id, source, reason],
            )
        recheck: list[int] = []
        if invoices_changed:
            cur = await conn.execute(
                "SELECT id FROM fin_pending_actions WHERE tenant = %s AND status = 'open' AND invoice_id = ANY(%s) ORDER BY id", [tenant, invoices_changed]
            )
            recheck = [int(row[0]) for row in await cur.fetchall()]
    return ImportResult(lines_added, lines_unchanged, tuple(conflicting), invoices_added, invoices_unchanged, tuple(invoices_changed), tuple(recheck))


async def import_statement(tenant: str, statement: Statement, lines: Sequence[BankLine]) -> ImportResult:
    """A statement's lines and its balances, together or not at all: the caller has already checked that they add up (`statement_refusal`), and this keeps the proof. A statement for the
    same account and last day that is already on file with other balances is refused, not replaced: a bank does not restate a closed statement."""
    async with get_connection() as conn:
        await _lock_ledger(conn, tenant)
        cur = await conn.execute(
            "INSERT INTO fin_statements (tenant, account, currency, period_start, period_end, opening, closing, line_count) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant, account, period_end) DO NOTHING RETURNING period_end",
            [tenant, statement.account, statement.currency, statement.start, statement.end, statement.opening, statement.closing, len(lines)],
        )
        if await cur.fetchone() is None:
            cur = await conn.execute(
                "SELECT currency, period_start, opening, closing FROM fin_statements WHERE tenant = %s AND account = %s AND period_end = %s", [tenant, statement.account, statement.end]
            )
            row = await cur.fetchone()
            if row is None or (row[0], row[1], Decimal(row[2]), Decimal(row[3])) != (statement.currency, statement.start, statement.opening, statement.closing):
                raise StatementRefusedError(f"a statement for account {statement.account!r} ending {statement.end} is already on file with other balances; a bank does not restate one")
        added, unchanged, conflicting = await _insert_lines(conn, tenant, lines)
    return ImportResult(added, unchanged, tuple(conflicting), 0, 0, (), ())


async def statements(tenant: str) -> list[Statement]:
    sql = "SELECT account, currency, period_start, period_end, opening, closing FROM fin_statements WHERE tenant = %s ORDER BY account, period_end"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant])
        return [Statement(account, currency, start, end, Decimal(opening), Decimal(closing)) for account, currency, start, end, opening, closing in await cur.fetchall()]


async def replace_ledger(
    tenant: str,
    vendors: Mapping[str, Sequence[str]],
    invoices: Sequence[Invoice],
    lines: Sequence[BankLine],
    rejected: Sequence[tuple[str, str, str]],
) -> None:
    """The tenant's whole ledger, replaced. Naturally idempotent: the delete and the inserts are one transaction, so a retry converges on the same rows. Refused, with nothing
    deleted, while an open hold points at an invoice the new ledger does not have: the check and the delete are one transaction, so no hold can slip in between."""
    async with get_connection() as conn:
        await _lock_ledger(conn, tenant)
        cur = await conn.execute(
            "SELECT id FROM fin_pending_actions WHERE tenant = %s AND status = 'open' AND NOT invoice_id = ANY(%s) ORDER BY id",
            [tenant, [inv.id for inv in invoices]],
        )
        orphaned = [int(row[0]) for row in await cur.fetchall()]
        if orphaned:
            raise LedgerInUseError(f"open actions {', '.join(str(i) for i in orphaned)} point at rows the new ledger does not have; release them, or import instead of replacing")
        await conn.execute("DELETE FROM fin_vendor_names WHERE tenant = %s", [tenant])
        await conn.execute("DELETE FROM fin_invoices WHERE tenant = %s", [tenant])
        await conn.execute("DELETE FROM fin_bank_lines WHERE tenant = %s", [tenant])
        await conn.execute("DELETE FROM fin_rejected_rows WHERE tenant = %s", [tenant])
        for vendor, names in vendors.items():
            for name in names:
                await conn.execute("INSERT INTO fin_vendor_names (tenant, vendor, name) VALUES (%s, %s, %s)", [tenant, vendor, name])
        for inv in invoices:
            await conn.execute(
                "INSERT INTO fin_invoices (tenant, id, vendor, number, amount, currency, kind, issued, due) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [tenant, inv.id, inv.vendor, inv.number, inv.amount, inv.currency, inv.kind.value, inv.issued, inv.due],
            )
        for ln in lines:
            await conn.execute(
                "INSERT INTO fin_bank_lines (tenant, id, posted, amount, currency, memo, counterparty, direction, account, counterparty_account) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [tenant, ln.id, ln.posted, ln.amount, ln.currency, ln.memo, ln.counterparty, ln.direction.value, ln.account, ln.counterparty_account],
            )
        for row_id, source, reason in rejected:
            await conn.execute("INSERT INTO fin_rejected_rows (tenant, id, source, reason) VALUES (%s, %s, %s, %s)", [tenant, row_id, source, reason])


async def record_action(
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
    """One pending action, exactly once at the row. Two keys can refuse the insert: `tool_call_id` (this very call, replayed) and `(tenant, idempotency_key)` (the same decision
    proposed again under a new call id, which `idempotent()` cannot see). Either way nothing is inserted and the row already there is read back."""
    insert = (
        "INSERT INTO fin_pending_actions (tenant, kind, invoice_id, reason, amount, currency, proposed_by, tool_call_id, idempotency_key, evidence) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(insert, [tenant, kind, invoice_id, reason, amount, currency, proposed_by, tool_call_id, idempotency_key, evidence])
        row = await cur.fetchone()
        if row is not None:
            return int(row[0]), True
        cur = await conn.execute(
            "SELECT id FROM fin_pending_actions WHERE tenant = %s AND (idempotency_key = %s OR tool_call_id = %s) ORDER BY id LIMIT 1", [tenant, idempotency_key, tool_call_id]
        )
        existing = await cur.fetchone()
    if existing is None:
        raise RuntimeError("a pending action was refused by a constraint but no row holds its keys")  # a CHECK, not a conflict: let the tool's timeout/idempotency layer report it
    return int(existing[0]), False


async def open_actions(tenant: str, kind: str | None = None) -> list[PendingAction]:
    sql = (
        "SELECT id, kind, invoice_id, reason, amount, currency, proposed_by, created_at, evidence FROM fin_pending_actions "
        "WHERE tenant = %s AND status = 'open' AND (%s::text IS NULL OR kind = %s) ORDER BY id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, kind, kind])
        return [PendingAction(id, k, inv, reason, Decimal(amount), ccy, by, at, ev) for id, k, inv, reason, amount, ccy, by, at, ev in await cur.fetchall()]


async def holds_on(tenant: str, invoice_id: str) -> list[PendingAction]:
    sql = (
        "SELECT id, kind, invoice_id, reason, amount, currency, proposed_by, created_at, evidence, status, released_by, released_at, release_reason FROM fin_pending_actions "
        "WHERE tenant = %s AND invoice_id = %s AND kind = 'hold_payment' ORDER BY id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, invoice_id])
        return [
            PendingAction(id, k, inv, reason, Decimal(amount), ccy, by, at, ev, status, released_by, released_at, why)
            for id, k, inv, reason, amount, ccy, by, at, ev, status, released_by, released_at, why in await cur.fetchall()
        ]


async def release_holds(tenant: str, invoice_id: str, released_by: str, reason: str) -> list[int]:
    """Lifts the open holds on one invoice. Naturally idempotent: only a row still `open` changes, and it changes once, so a repeat finds nothing. The released row's idempotency key
    gets the row id appended, so the unique key is free for the next hold on the same invoice."""
    sql = (
        "UPDATE fin_pending_actions SET status = 'released', released_by = %s, released_at = now(), release_reason = %s, idempotency_key = idempotency_key || '#released-' || id::text "
        "WHERE tenant = %s AND invoice_id = %s AND kind = 'hold_payment' AND status = 'open' RETURNING id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [released_by, reason, tenant, invoice_id])
        return sorted(int(row[0]) for row in await cur.fetchall())


async def holds_proposed_since(tenant: str, principal: str, since: datetime) -> int:
    sql = "SELECT count(*) FROM fin_pending_actions WHERE tenant = %s AND kind = 'hold_payment' AND proposed_by = %s AND created_at >= %s"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, principal, since])
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def known_accounts(tenant: str) -> dict[str, list[KnownAccount]]:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT vendor, account, last_paid, verified_on FROM fin_vendor_accounts WHERE tenant = %s ORDER BY vendor, account", [tenant])
        known: dict[str, list[KnownAccount]] = defaultdict(list)
        for vendor, account, last_paid, verified_on in await cur.fetchall():
            known[vendor].append(KnownAccount(account, last_paid, verified_on))
        return dict(known)


async def import_accounts(tenant: str, rows: Sequence[tuple[str, str, date | None]]) -> int:
    """One statement per row inside one transaction. `last_paid` only moves forward (`GREATEST` ignores a NULL), so replaying an older history changes nothing."""
    sql = (
        "INSERT INTO fin_vendor_accounts (tenant, vendor, account, last_paid) VALUES (%s, %s, %s, %s) "
        "ON CONFLICT (tenant, vendor, account) DO UPDATE SET last_paid = GREATEST(fin_vendor_accounts.last_paid, EXCLUDED.last_paid) RETURNING (xmax = 0)"
    )
    added = 0
    async with get_connection() as conn:
        for vendor, account, last_paid in rows:
            cur = await conn.execute(sql, [tenant, vendor, account, last_paid])
            row = await cur.fetchone()
            added += 1 if row and row[0] else 0
    return added


async def verify_account(tenant: str, vendor: str, account: str, verified_by: str, on: date) -> bool:
    sql = (
        "INSERT INTO fin_vendor_accounts (tenant, vendor, account, verified_on, verified_by) VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT (tenant, vendor, account) DO UPDATE SET verified_on = EXCLUDED.verified_on, verified_by = EXCLUDED.verified_by RETURNING (xmax = 0)"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, vendor, account, on, verified_by])
        row = await cur.fetchone()
    return bool(row and row[0])


def _line_json(line: BatchLine) -> dict[str, str | int]:
    return {"n": line.n, "payee": line.payee, "account": line.account, "amount": str(line.amount), "currency": line.currency, "reference": line.reference, "invoice": line.invoice}


async def record_batch(tenant: str, batch: StoredBatch) -> bool:
    sql = (
        "INSERT INTO fin_payment_batches (tenant, id, submitted_by, lines, unread) VALUES (%s, %s, %s, %s::jsonb, %s::jsonb) ON CONFLICT (tenant, id) DO NOTHING RETURNING id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, batch.id, batch.submitted_by, json.dumps([_line_json(ln) for ln in batch.lines]), json.dumps(batch.unread)])
        return await cur.fetchone() is not None


async def batch(tenant: str, batch_id: str) -> StoredBatch | None:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id, submitted_by, submitted_at, lines, unread FROM fin_payment_batches WHERE tenant = %s AND id = %s", [tenant, batch_id])
        row = await cur.fetchone()
    if row is None:
        return None
    lines = tuple(BatchLine(d["n"], d["payee"], d["account"], Decimal(d["amount"]), d["currency"], d["reference"], d["invoice"]) for d in row[3])
    return StoredBatch(row[0], row[1], row[2], lines, tuple((a, b) for a, b in row[4]))


async def contacts(tenant: str, vendor: str) -> list[Contact]:
    sql = "SELECT kind, value, first_seen, baseline FROM fin_vendor_contacts WHERE tenant = %s AND vendor = %s ORDER BY first_seen, kind, value"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, vendor])
        return [Contact(kind, value, first_seen, baseline) for kind, value, first_seen, baseline in await cur.fetchall()]


async def import_contacts(tenant: str, vendor_contacts: Mapping[str, Sequence[tuple[str, str]]], now: datetime) -> ContactImport:
    """Adds what is new and deletes nothing. The first load of a tenant (no row yet) is the baseline; after it, a vendor that already had a contact of a kind and gets another is `changed`.
    One transaction under the tenant's lock, so two loads cannot both believe they are the first."""
    added, changed = 0, []
    async with get_connection() as conn:
        await _lock_ledger(conn, tenant)
        cur = await conn.execute("SELECT 1 FROM fin_vendor_contacts WHERE tenant = %s LIMIT 1", [tenant])
        baseline = await cur.fetchone() is None
        for vendor, pairs in vendor_contacts.items():
            for kind, value in pairs:
                cur = await conn.execute("SELECT count(*) FROM fin_vendor_contacts WHERE tenant = %s AND vendor = %s AND kind = %s", [tenant, vendor, kind])
                had = int((await cur.fetchone() or [0])[0])
                cur = await conn.execute(
                    "INSERT INTO fin_vendor_contacts (tenant, vendor, kind, value, first_seen, baseline) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING value",
                    [tenant, vendor, kind, value, now, baseline],
                )
                if await cur.fetchone() is not None:
                    added += 1
                    if had and not baseline and (vendor, kind) not in changed:
                        changed.append((vendor, kind))
    return ContactImport(added, tuple(changed), baseline)


async def record_callback(tenant: str, mail_id: str, vendor: str, callback: Callback, idempotency_key: str, tool_call_id: str) -> tuple[int, bool]:
    """One callback, exactly once at the row (the same two keys as `record_action`): either one refusing the insert reads the row already there back."""
    insert = (
        "INSERT INTO fin_callbacks (tenant, mail_id, vendor, phone, called_by, called_at, confirmed, note, tool_call_id, idempotency_key) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(insert, [tenant, mail_id, vendor, callback.phone, callback.called_by, callback.called_at, callback.confirmed, callback.note, tool_call_id, idempotency_key])
        row = await cur.fetchone()
        if row is not None:
            return int(row[0]), True
        cur = await conn.execute("SELECT id FROM fin_callbacks WHERE tenant = %s AND (idempotency_key = %s OR tool_call_id = %s) ORDER BY id LIMIT 1", [tenant, idempotency_key, tool_call_id])
        existing = await cur.fetchone()
    if existing is None:
        raise RuntimeError("a callback was refused by a constraint but no row holds its keys")  # a CHECK, not a conflict: let the tool's timeout/idempotency layer report it
    return int(existing[0]), False


async def callbacks(tenant: str, mail_id: str) -> list[Callback]:
    sql = "SELECT phone, called_by, called_at, confirmed, note, id FROM fin_callbacks WHERE tenant = %s AND mail_id = %s ORDER BY id"
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, mail_id])
        return [Callback(phone, by, at, confirmed, note, int(row_id)) for phone, by, at, confirmed, note, row_id in await cur.fetchall()]


def _left_json(left: LeftOut) -> dict[str, str]:
    return {"invoice_id": left.invoice_id, "invoice_number": left.invoice_number, "vendor": left.vendor, "amount": str(left.amount), "currency": left.currency, "why": left.why}


async def record_run(tenant: str, run: StoredRun) -> bool:
    """One transaction: the header and every line, or none. The same digest is the same run, so a repeat inserts nothing and returns False."""
    async with get_connection() as conn:
        cur = await conn.execute(
            "INSERT INTO fin_payment_runs (tenant, id, prepared_by, prepared_at, execute_on, file_key, left_out) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (tenant, id) DO NOTHING RETURNING id",
            [tenant, run.id, run.prepared_by, run.prepared_at, run.execute_on, run.file_key, json.dumps([_left_json(x) for x in run.left_out])],
        )
        if await cur.fetchone() is None:
            return False
        for ln in run.lines:
            await conn.execute(
                "INSERT INTO fin_payment_run_lines (tenant, run_id, n, invoice_id, invoice_number, vendor, payee, account, amount, currency, end_to_end_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [tenant, run.id, ln.n, ln.invoice_id, ln.invoice_number, ln.vendor, ln.payee, ln.account, ln.amount, ln.currency, ln.end_to_end_id],
            )
    return True


async def in_flight(tenant: str, since: datetime) -> dict[str, str]:
    sql = (
        "SELECT l.invoice_id, r.id FROM fin_payment_run_lines l JOIN fin_payment_runs r ON r.tenant = l.tenant AND r.id = l.run_id "
        "WHERE l.tenant = %s AND r.prepared_at >= %s ORDER BY r.prepared_at, l.invoice_id"
    )
    async with get_connection() as conn:
        cur = await conn.execute(sql, [tenant, since])
        return dict(await cur.fetchall())


async def run(tenant: str, run_id: str) -> StoredRun | None:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id, prepared_by, prepared_at, execute_on, file_key, left_out FROM fin_payment_runs WHERE tenant = %s AND id = %s", [tenant, run_id])
        head = await cur.fetchone()
        if head is None:
            return None
        cur = await conn.execute(
            "SELECT n, invoice_id, invoice_number, vendor, payee, account, amount, currency, end_to_end_id FROM fin_payment_run_lines WHERE tenant = %s AND run_id = %s ORDER BY n", [tenant, run_id]
        )
        lines = tuple(RunLine(n, inv, num, vendor, payee, account, Decimal(amount), currency, e2e) for n, inv, num, vendor, payee, account, amount, currency, e2e in await cur.fetchall())
    left = tuple(LeftOut(d["invoice_id"], d["invoice_number"], d["vendor"], Decimal(d["amount"]), d["currency"], d["why"]) for d in head[5])
    return StoredRun(head[0], head[1], head[2], head[3], head[4], lines, left)


async def latest_run(tenant: str) -> StoredRun | None:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id FROM fin_payment_runs WHERE tenant = %s ORDER BY prepared_at DESC, id DESC LIMIT 1", [tenant])
        head = await cur.fetchone()
    return await run(tenant, head[0]) if head is not None else None


async def runs_between(tenant: str, first: date, last: date) -> list[StoredRun]:
    async with get_connection() as conn:
        cur = await conn.execute("SELECT id FROM fin_payment_runs WHERE tenant = %s AND execute_on BETWEEN %s AND %s ORDER BY execute_on, id", [tenant, first, last])
        ids = [row[0] for row in await cur.fetchall()]
    return [r for r in [await run(tenant, run_id) for run_id in ids] if r is not None]

