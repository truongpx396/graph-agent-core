"""A fake for `AnswerTrailStore` (`app/ports/outbound/trails.py`): one trail per tenant, thread and answer, and one open turn per conversation."""
from typing import Any

OPEN = None


class InMemoryAnswerTrailStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str | None], dict[str, Any]] = {}
        self.fail: Exception | None = None

    def _check(self) -> None:
        if self.fail is not None:
            raise self.fail

    async def take_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        self._check()
        return self.rows.pop((tenant, thread_id, OPEN), None)

    async def peek_open(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        self._check()
        return self.rows.get((tenant, thread_id, OPEN))

    async def keep_open(self, tenant: str, thread_id: str, trail: dict[str, Any]) -> None:
        self._check()
        self.rows[(tenant, thread_id, OPEN)] = trail

    async def keep(self, tenant: str, thread_id: str, message_id: str, trail: dict[str, Any]) -> None:
        self._check()
        self.rows[(tenant, thread_id, message_id)] = trail

    async def trails(self, tenant: str, thread_id: str) -> dict[str, dict[str, Any]]:
        self._check()
        return {key[2]: trail for key, trail in self.rows.items() if key[:2] == (tenant, thread_id) and key[2] is not OPEN}

    async def delete_thread(self, tenant: str, thread_id: str) -> None:
        self._check()
        for key in [key for key in self.rows if key[:2] == (tenant, thread_id)]:
            del self.rows[key]

    def open_trail(self, tenant: str, thread_id: str) -> dict[str, Any] | None:
        return self.rows.get((tenant, thread_id, OPEN))
