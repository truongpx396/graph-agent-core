"""Fakes for `SessionStore` (`app/ports/outbound/sessions.py`) and `Checkpointing` (`app/ports/outbound/checkpointing.py`).

`tests/adapters/outbound/postgres/test_sessions_sweep_sql.py` pins the SQL the real store runs, and `tests/integration/test_checkpoint_retention_real_postgres.py`
the real tables; these say what the methods MEAN, for the tests of what is built on them."""
import builtins
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver

from app.ports.outbound.sessions import SessionRef


class InMemorySessionStore:
    """`rows` by thread id; a test sets `last_active_at` directly to age a thread. `log` is shared with `InMemoryCheckpointing` to see the order of calls."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.log = log if log is not None else []
        self.fail_delete: Exception | None = None

    def add(
        self, thread_id: str, *, tenant: str = "acme", principal: str = "alice", domain: str = "ecorp", last_active_at: datetime | None = None, shared: bool = False,
        created_at: datetime | None = None,
        title: str = "t",
        labels: Sequence[str] = (),
    ) -> None:
        now = datetime.now(UTC)
        self.rows[thread_id] = {
            "thread_id": thread_id, "tenant": tenant, "principal": principal, "domain": domain, "title": title, "shared": shared,
            "created_at": created_at or now, "last_active_at": last_active_at or now,
            "approval_waiting": None,  # as a new row: nothing recorded
            "labels": list(labels),
            "stopped": None,
        }

    def _owned(self, tenant: str, principal: str, thread_id: str, domain: str) -> bool:
        row = self.rows.get(thread_id)
        return row is not None and (row["tenant"], row["principal"], row["domain"]) == (tenant, principal, domain)

    async def touch(self, tenant: str, principal: str, thread_id: str, title: str, domain: str) -> None:
        if thread_id in self.rows:
            self.rows[thread_id]["last_active_at"] = datetime.now(UTC)
        else:
            self.add(thread_id, tenant=tenant, principal=principal, domain=domain)

    async def claim(
        self, tenant: str, principal: str, thread_id: str, title: str, domain: str, *, shared: bool = False, labels: Sequence[str] = ()
    ) -> bool:
        if thread_id not in self.rows:
            self.add(thread_id, tenant=tenant, principal=principal, domain=domain, shared=shared, title=title, labels=labels)
        return self._owned(tenant, principal, thread_id, domain)

    async def owns(self, tenant: str, principal: str, thread_id: str, domain: str) -> bool:
        return self._owned(tenant, principal, thread_id, domain)

    async def list(self, tenant: str, principal: str, domain: str | None) -> list[dict[str, Any]]:
        mine = [{**r, "waiting": r["approval_waiting"] is True} for r in self.rows.values() if (r["tenant"], r["principal"]) == (tenant, principal) and domain in (None, r["domain"])]
        return sorted(mine, key=lambda r: r["last_active_at"], reverse=True)

    async def find(self, tenant: str, thread_id: str, domain: str) -> SessionRef | None:
        row = self.rows.get(thread_id)
        if row is None or (row["tenant"], row["domain"]) != (tenant, domain):
            return None
        return SessionRef(principal=row["principal"], shared=row["shared"], title=row["title"])

    async def list_shared(self, tenant: str, domain: str, limit: int, *, flagged_only: bool = False) -> builtins.list[dict[str, Any]]:
        rows = [r for r in self.rows.values() if (r["tenant"], r["domain"]) == (tenant, domain) and (r["shared"] or not flagged_only)]
        return [{**r, "waiting": r["approval_waiting"] is True} for r in sorted(rows, key=lambda r: r["last_active_at"], reverse=True)[:limit]]

    async def list_waiting_shared(
        self, tenant: str, domains: Sequence[str], limit: int, *, flagged_domains: Sequence[str] = ()
    ) -> builtins.list[dict[str, Any]]:
        rows = [
            r for r in self.rows.values()
            if r["tenant"] == tenant and (r["domain"] in domains or (r["shared"] and r["domain"] in flagged_domains)) and r["approval_waiting"] is not False
        ]
        rows.sort(key=lambda r: r["last_active_at"], reverse=True)
        rows.sort(key=lambda r: r["approval_waiting"] is None)  # stable: marked first, each still most recently active first
        return [{**r, "checked": r["approval_waiting"] is not None} for r in rows[:limit]]

    async def count_team_runs(self, tenant: str, *, since: datetime | None = None, waiting_only: bool = False) -> int:
        return sum(
            1 for r in self.rows.values()
            if r["tenant"] == tenant and r["shared"]
            and (since is None or r["created_at"] >= since) and (not waiting_only or r["approval_waiting"] is True)
        )

    async def list_expired_waiting(self, before: datetime, limit: int) -> builtins.list[dict[str, Any]]:
        old = sorted((r for r in self.rows.values() if r["shared"] and r["approval_waiting"] is True and r["last_active_at"] < before), key=lambda r: (r["last_active_at"], r["thread_id"]))
        return [{k: r[k] for k in ("thread_id", "tenant", "principal", "domain", "title")} for r in old[:limit]]

    async def set_approval_waiting(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, only_unchecked: bool = False) -> None:
        row = self.rows.get(thread_id)
        if row is None or (row["tenant"], row["domain"]) != (tenant, domain) or (principal is not None and row["principal"] != principal):
            return
        if not (only_unchecked and row["approval_waiting"] is not None):
            row["approval_waiting"] = waiting

    async def set_turn_end(self, tenant: str, principal: str | None, thread_id: str, domain: str, *, waiting: bool, stopped: str | None) -> None:
        row = self.rows.get(thread_id)
        if row is None or (row["tenant"], row["domain"]) != (tenant, domain) or (principal is not None and row["principal"] != principal):
            return
        row["approval_waiting"], row["stopped"] = waiting, stopped

    async def list_waiting(self, tenant: str, principal: str, domain: str | None, limit: int) -> builtins.list[dict[str, Any]]:
        rows = [r for r in await self.list(tenant, principal, domain) if r["approval_waiting"] is not False]
        rows.sort(key=lambda r: r["approval_waiting"] is None)  # stable: marked first, each still most recently active first
        return [{**r, "checked": r["approval_waiting"] is not None} for r in rows[:limit]]

    async def list_inactive(self, before: datetime, limit: int, after: tuple[datetime, str] | None = None) -> builtins.list[dict[str, Any]]:
        quiet = sorted((r for r in self.rows.values() if r["last_active_at"] < before), key=lambda r: (r["last_active_at"], r["thread_id"]))
        if after is not None:
            quiet = [r for r in quiet if (r["last_active_at"], r["thread_id"]) > after]
        return [dict(r) for r in quiet[:limit]]

    async def sample_active(
        self, start: datetime, end: datetime, limit: int, tenants: tuple[str, ...] = ()
    ) -> builtins.list[dict[str, Any]]:
        inside = [r for r in self.rows.values() if start <= r["last_active_at"] < end and (not tenants or r["tenant"] in tenants)]
        return [dict(r) for r in sorted(inside, key=lambda r: r["thread_id"])[:limit]]  # deterministic where the real one is random

    async def delete(self, tenant: str, principal: str, thread_id: str, domain: str, *, inactive_before: datetime | None = None) -> bool:
        self.log.append(f"row:{thread_id}")
        if self.fail_delete is not None:
            raise self.fail_delete
        if not self._owned(tenant, principal, thread_id, domain):
            return False
        if inactive_before is not None and not self.rows[thread_id]["last_active_at"] < inactive_before:
            return False
        del self.rows[thread_id]
        return True


class InMemoryCheckpointing:
    """Remembers which threads were deleted. `open` must run first, as the adapter's does. `on_delete` runs inside `delete_thread`, to script a conversation
    that wakes up while it is being deleted; `fail_for` makes a thread's delete raise."""

    def __init__(self, log: list[str] | None = None) -> None:
        self.log = log if log is not None else []
        self.opened = False
        self.closed = False
        self.deleted: list[str] = []
        self.fail_for: set[str] = set()
        self.on_delete: Callable[[str], None] | None = None
        self.saver = MemorySaver()  # one for the life of the fake, so state a test seeds is what a later `open()` reads

    async def open(self) -> BaseCheckpointSaver[Any]:
        self.opened, self.closed = True, False
        return self.saver

    async def close(self) -> None:
        self.closed = True

    async def delete_thread(self, thread_id: str) -> None:
        if not self.opened:
            raise RuntimeError("delete_thread was called before open()")
        self.log.append(f"checkpoints:{thread_id}")
        if thread_id in self.fail_for:
            raise ConnectionError("the checkpointer is unreachable")
        self.deleted.append(thread_id)
        if self.on_delete is not None:
            self.on_delete(thread_id)
