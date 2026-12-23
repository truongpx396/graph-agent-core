"""A fake for `PaymentRunStore` (`app/domains/finance/ports.py`): each tenant's prepared runs in memory, with the SQL's rules (a run is kept under its digest, the same set of payments is one row,
`in_flight` reads only runs prepared at or after the cut, one tenant never sees another's)."""
from collections import defaultdict
from datetime import date, datetime

from app.domains.finance.ports import StoredRun


class InMemoryPaymentRunStore:
    def __init__(self) -> None:
        self.tenants: dict[str, dict[str, StoredRun]] = defaultdict(dict)

    async def record_run(self, tenant: str, run: StoredRun) -> bool:
        if run.id in self.tenants[tenant]:
            return False
        self.tenants[tenant][run.id] = run
        return True

    async def in_flight(self, tenant: str, since: datetime) -> dict[str, str]:
        found: dict[str, str] = {}
        for run in sorted(self.tenants[tenant].values(), key=lambda r: r.prepared_at):
            if run.prepared_at >= since:
                found.update({ln.invoice_id: run.id for ln in run.lines})
        return found

    async def run(self, tenant: str, run_id: str) -> StoredRun | None:
        return self.tenants[tenant].get(run_id)

    async def latest_run(self, tenant: str) -> StoredRun | None:
        return max(self.tenants[tenant].values(), key=lambda r: (r.prepared_at, r.id), default=None)

    async def runs_between(self, tenant: str, first: date, last: date) -> list[StoredRun]:
        return sorted((r for r in self.tenants[tenant].values() if first <= r.execute_on <= last), key=lambda r: (r.execute_on, r.id))

