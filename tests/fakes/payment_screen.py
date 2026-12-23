"""A fake for `PaymentScreenStore` (`app/domains/finance/ports.py`): the accounts and batches of each tenant in memory, with the SQL's rules (`last_paid` only moves forward, a batch is
kept under its digest, one tenant never sees another's)."""
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from app.domains.finance.ports import StoredBatch
from app.domains.finance.rules.payment_screen import KnownAccount


@dataclass
class _Tenant:
    accounts: dict[tuple[str, str], KnownAccount] = field(default_factory=dict)  # (vendor, account) -> what is known
    verified_by: dict[tuple[str, str], str] = field(default_factory=dict)
    batches: dict[str, StoredBatch] = field(default_factory=dict)


class InMemoryPaymentScreenStore:
    def __init__(self) -> None:
        self.tenants: dict[str, _Tenant] = defaultdict(_Tenant)

    async def known_accounts(self, tenant: str) -> dict[str, list[KnownAccount]]:
        out: dict[str, list[KnownAccount]] = defaultdict(list)
        for (vendor, _), known in sorted(self.tenants[tenant].accounts.items()):
            out[vendor].append(known)
        return dict(out)

    async def import_accounts(self, tenant: str, rows: Sequence[tuple[str, str, date | None]]) -> int:
        added = 0
        accounts = self.tenants[tenant].accounts
        for vendor, account, last_paid in rows:
            current = accounts.get((vendor, account))
            if current is None:
                accounts[(vendor, account)] = KnownAccount(account, last_paid, None)
                added += 1
            elif last_paid is not None and (current.last_paid is None or last_paid > current.last_paid):
                accounts[(vendor, account)] = replace(current, last_paid=last_paid)
        return added

    async def verify_account(self, tenant: str, vendor: str, account: str, verified_by: str, on: date) -> bool:
        accounts = self.tenants[tenant].accounts
        current = accounts.get((vendor, account))
        accounts[(vendor, account)] = KnownAccount(account, current.last_paid if current else None, on)
        self.tenants[tenant].verified_by[(vendor, account)] = verified_by
        return current is None

    async def record_batch(self, tenant: str, batch: StoredBatch) -> bool:
        batches = self.tenants[tenant].batches
        if batch.id in batches:
            return False
        batches[batch.id] = batch
        return True

    async def batch(self, tenant: str, batch_id: str) -> StoredBatch | None:
        return self.tenants[tenant].batches.get(batch_id)
