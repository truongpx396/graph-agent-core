"""A fake for `ToolCallLedger` (`app/ports/outbound/idempotency.py`): claims in memory, so the first call of an id runs and a replay gets its stored
result, as the Postgres ledger's `INSERT ... ON CONFLICT DO NOTHING` gives."""


class InMemoryToolCallLedger:
    def __init__(self) -> None:
        self.results: dict[str, str | None] = {}

    async def claim_or_cached(self, tool_call_id: str, tenant: str, thread_id: str | None, tool_name: str) -> str | None:
        if tool_call_id not in self.results:
            self.results[tool_call_id] = None
            return None
        return self.results[tool_call_id]

    async def store_result(self, tool_call_id: str, result: str) -> None:
        self.results[tool_call_id] = result

    async def sweep(self, older_than_hours: int) -> int:
        return 0
