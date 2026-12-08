"""A fake for `TeamChannel` (`app/ports/outbound/notify.py`): it records what was posted. The real one never raises, so neither does this."""


class RecordingTeamChannel:
    def __init__(self) -> None:
        self.posted: list[dict[str, str | None]] = []

    async def post(
        self, channel: str, message: str, *, tenant: str | None = None, domain: str | None = None, severity: str = "info", thread_id: str | None = None
    ) -> str:
        self.posted.append({"channel": channel, "message": message, "tenant": tenant, "domain": domain, "severity": severity, "thread_id": thread_id})
        return "posted"
