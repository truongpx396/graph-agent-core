"""A fake for `UnansweredStore` (`app/ports/outbound/unanswered.py`): one row per tenant, conversation and answer, grouped by wording when read."""
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from app.ports.outbound.unanswered import Asked


class InMemoryUnansweredStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.fail: Exception | None = None

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    async def record(self, *, tenant, principal, domain, thread_id, message_id, question, key, searched_for, reason, keep_days) -> bool:
        self._check()
        if (tenant, thread_id, message_id) in self.rows:
            return False
        self.rows[(tenant, thread_id, message_id)] = {
            "principal": principal, "domain": domain, "question": question, "key": key, "searched_for": searched_for, "reason": reason, "asked_at": datetime.now(UTC), "settled": False,
        }
        return True

    async def withdraw(self, tenant, thread_id, message_id) -> None:
        self._check()
        if (row := self.rows.get((tenant, thread_id, message_id))) and row["reason"] == "not_helpful":
            del self.rows[(tenant, thread_id, message_id)]

    async def list_open(self, tenant, domains, keep_days, limit) -> list[Asked]:
        self._check()
        since, groups = datetime.now(UTC) - timedelta(days=keep_days), {}
        for (owner, _, _), row in self.rows.items():
            if owner == tenant and row["domain"] in domains and not row["settled"] and row["asked_at"] >= since:
                groups.setdefault((row["domain"], row["key"]), []).append(row)
        found = [
            Asked(
                domain=domain, key=key, question=max(rows, key=lambda r: r["asked_at"])["question"], searched_for=next((r["searched_for"] for r in rows if r["searched_for"]), None),
                reason=Counter(r["reason"] for r in rows).most_common(1)[0][0], times=len(rows), people=frozenset(r["principal"] for r in rows), last_asked=max(r["asked_at"] for r in rows),
            )
            for (domain, key), rows in groups.items()
        ]
        return sorted(found, key=lambda a: -a.times)[:limit]

    async def settle(self, tenant, domain, keys, until, *, settled) -> int:
        self._check()
        changed = [r for (owner, _, _), r in self.rows.items() if owner == tenant and r["domain"] == domain and r["key"] in keys and r["asked_at"] <= until and r["settled"] != settled]
        for row in changed:
            row["settled"] = settled
        return len(changed)

    async def delete_thread(self, tenant, thread_id) -> None:
        self._check()
        for key in [key for key in self.rows if key[:2] == (tenant, thread_id)]:
            del self.rows[key]
