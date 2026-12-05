"""A fake for `ApprovalHints` (`app/ports/outbound/approval_hints.py`): it records what a worker announced, and can be made to fail."""


class RecordingApprovalHints:
    def __init__(self) -> None:
        self.announced: list[tuple[str, str, str, str]] = []
        self.fail: Exception | None = None

    async def announce(self, tenant: str, principal: str, thread_id: str, domain: str) -> None:
        if self.fail is not None:
            raise self.fail
        self.announced.append((tenant, principal, thread_id, domain))
