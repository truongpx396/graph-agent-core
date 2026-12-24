"""A fake for `LedgerStore` (`app/domains/finance/ports.py`): each tenant's ledger in memory, read with the same scoping as the SQL (the tenant's rows, lines up to a day).

It follows the SQL's import rules (a line is kept, an invoice updated, an alias never moves), which tests/integration/test_finance_ledger_real_postgres.py checks against a real
Postgres. It does not know the open actions, so its `replace_ledger` has no `LedgerInUseError` guard: that one is the store's, in the same transaction as the delete."""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from app.domains.finance.ports import ImportResult, StatementRefusedError
from app.domains.finance.rules.reconciliation import BankLine, Invoice, same_bank_line
from app.domains.finance.rules.statements import Statement


@dataclass
class _Ledger:
    vendors: dict[str, list[str]] = field(default_factory=dict)
    invoices: list[Invoice] = field(default_factory=list)
    lines: list[BankLine] = field(default_factory=list)
    rejected: list[tuple[str, str, str]] = field(default_factory=list)
    statements: list[Statement] = field(default_factory=list)


class InMemoryLedgerStore:
    def __init__(self) -> None:
        self.tenants: dict[str, _Ledger] = defaultdict(_Ledger)

    @classmethod
    def seeded(cls, tenant: str) -> "InMemoryLedgerStore":
        """The seeded sample month (`scripts/tools/finance_sample.py`) already loaded for `tenant`: what an eval world and a demo read."""
        from scripts.tools.finance_sample import (
            VENDORS,
            run,
        )

        sample, cleaned, _ = run()
        store = cls()
        store.tenants[tenant] = _Ledger(
            {vendor: list(names) for vendor, (names, _) in VENDORS.items()},
            list(sample.invoices),
            [ln for c in cleaned for ln in c.lines],
            [(row_id, c.source, why) for c in cleaned for row_id, why in c.rejected],
        )
        return store

    async def vendor_names(self, tenant: str) -> dict[str, list[str]]:
        return {vendor: list(names) for vendor, names in self.tenants[tenant].vendors.items()}

    async def invoices(self, tenant: str) -> list[Invoice]:
        return sorted(self.tenants[tenant].invoices, key=lambda inv: inv.id)

    async def bank_lines(self, tenant: str, until: date) -> list[BankLine]:
        return sorted((ln for ln in self.tenants[tenant].lines if ln.posted <= until), key=lambda ln: (ln.posted, ln.id))

    async def bank_line_span(self, tenant: str) -> tuple[date, date] | None:
        days = [ln.posted for ln in self.tenants[tenant].lines]
        return (min(days), max(days)) if days else None

    async def rejected_rows(self, tenant: str) -> list[tuple[str, str, str]]:
        return sorted(self.tenants[tenant].rejected)

    async def replace_ledger(
        self,
        tenant: str,
        vendors: Mapping[str, Sequence[str]],
        invoices: Sequence[Invoice],
        lines: Sequence[BankLine],
        rejected: Sequence[tuple[str, str, str]],
    ) -> None:
        self.tenants[tenant] = _Ledger({v: list(n) for v, n in vendors.items()}, list(invoices), list(lines), list(rejected))

    async def import_statement(self, tenant: str, statement: Statement, lines: Sequence[BankLine]) -> ImportResult:
        ledger = self.tenants[tenant]
        on_file = next((s for s in ledger.statements if (s.account, s.end) == (statement.account, statement.end)), None)
        if on_file is not None and on_file != statement:
            raise StatementRefusedError(f"a statement for account {statement.account!r} ending {statement.end} is already on file with other balances; a bank does not restate one")
        if on_file is None:
            ledger.statements.append(statement)
        return await self.import_ledger(tenant, {}, [], lines, [])

    async def statements(self, tenant: str) -> list[Statement]:
        return sorted(self.tenants[tenant].statements, key=lambda s: (s.account, s.end))

    async def import_ledger(
        self,
        tenant: str,
        vendors: Mapping[str, Sequence[str]],
        invoices: Sequence[Invoice],
        lines: Sequence[BankLine],
        rejected: Sequence[tuple[str, str, str]],
    ) -> ImportResult:
        ledger = self.tenants[tenant]
        for vendor, names in vendors.items():
            known = ledger.vendors.setdefault(vendor, [])
            known.extend(name for name in names if all(name not in other for other in ledger.vendors.values()))
        by_id = {inv.id: inv for inv in ledger.invoices}
        added = unchanged = 0
        changed_ids: list[str] = []
        for inv in invoices:
            if inv.id not in by_id:
                added += 1
            elif by_id[inv.id] != inv:
                changed_ids.append(inv.id)
            else:
                unchanged += 1
            by_id[inv.id] = inv
        ledger.invoices = list(by_id.values())
        kept = {ln.id: ln for ln in ledger.lines}
        lines_added, conflicting, same = 0, [], 0
        for ln in lines:
            if ln.id not in kept:
                kept[ln.id] = ln
                lines_added += 1
            elif not same_bank_line(kept[ln.id], ln):
                conflicting.append(ln.id)
            else:
                same += 1
                if ln.counterparty_account and not kept[ln.id].counterparty_account:
                    kept[ln.id] = ln
        ledger.lines = list(kept.values())
        ledger.rejected = [r for r in ledger.rejected if r[0] not in {ln.id for ln in lines}]
        known_rejected = {r[0]: r for r in ledger.rejected}
        known_rejected.update({r[0]: r for r in rejected})
        ledger.rejected = list(known_rejected.values())
        return ImportResult(lines_added, same, tuple(conflicting), added, unchanged, tuple(changed_ids), ())
