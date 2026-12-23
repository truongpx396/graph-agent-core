"""A fake for `CallbackStore` (`app/domains/finance/ports.py`): each tenant's vendor contacts and callbacks in memory, with the SQL's rules (the first load is the baseline, a number is added once,
a changed contact is reported, one callback lands once under either key, one tenant never sees another's)."""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from app.domains.finance.ports import ContactImport
from app.domains.finance.rules.callback import Callback, Contact


@dataclass
class _Tenant:
    contacts: dict[tuple[str, str, str], Contact] = field(default_factory=dict)  # (vendor, kind, value)
    rows: list[tuple[int, str, str, Callback, str, str]] = field(default_factory=list)  # (id, mail_id, vendor, callback, idempotency_key, tool_call_id)


class InMemoryCallbackStore:
    def __init__(self) -> None:
        self.tenants: dict[str, _Tenant] = defaultdict(_Tenant)

    async def contacts(self, tenant: str, vendor: str) -> list[Contact]:
        return sorted((c for (v, _, _), c in self.tenants[tenant].contacts.items() if v == vendor), key=lambda c: (c.first_seen, c.kind, c.value))

    async def import_contacts(self, tenant: str, vendor_contacts: Mapping[str, Sequence[tuple[str, str]]], now: datetime) -> ContactImport:
        held = self.tenants[tenant].contacts
        baseline = not held
        added, changed = 0, []
        for vendor, pairs in vendor_contacts.items():
            for kind, value in pairs:
                had = any(v == vendor and k == kind for (v, k, _) in held)
                if (vendor, kind, value) in held:
                    continue
                held[(vendor, kind, value)] = Contact(kind, value, now, baseline)
                added += 1
                if had and not baseline and (vendor, kind) not in changed:
                    changed.append((vendor, kind))
        return ContactImport(added, tuple(changed), baseline)

    async def record_callback(self, tenant: str, mail_id: str, vendor: str, callback: Callback, idempotency_key: str, tool_call_id: str) -> tuple[int, bool]:
        rows = self.tenants[tenant].rows
        for row_id, _, _, _, key, call in rows:
            if key == idempotency_key or call == tool_call_id:
                return row_id, False
        rows.append((len(rows) + 1, mail_id, vendor, callback, idempotency_key, tool_call_id))
        return len(rows), True

    async def callbacks(self, tenant: str, mail_id: str) -> list[Callback]:
        return [replace(cb, id=row_id) for row_id, mail, _, cb, _, _ in self.tenants[tenant].rows if mail == mail_id]
