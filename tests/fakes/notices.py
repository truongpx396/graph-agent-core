"""A fake for `NoticeStore` (`app/ports/outbound/notices.py`): notices in memory, read with the same rule as the SQL (the tenant's, of these domains or of none)."""
from collections.abc import Sequence
from datetime import UTC, datetime

from app.ports.outbound.notices import Notice, Severity


class InMemoryNoticeStore:
    def __init__(self) -> None:
        self.rows: list[tuple[str, Notice]] = []
        self.fail: Exception | None = None  # set to make `record` raise, as an unreachable database does

    async def record(self, tenant: str, domain: str | None, channel: str, severity: Severity, text: str, thread_id: str | None) -> None:
        if self.fail is not None:
            raise self.fail
        self.rows.append((tenant, Notice(len(self.rows) + 1, domain, channel, severity, text, thread_id, datetime.now(UTC))))

    async def list_for(self, tenant: str, domains: Sequence[str], limit: int) -> list[Notice]:
        if not domains:
            return []
        found = [n for t, n in self.rows if t == tenant and (n.domain is None or n.domain in domains)]
        return sorted(found, key=lambda n: (n.severity == "critical", n.created_at, n.id), reverse=True)[:limit]
