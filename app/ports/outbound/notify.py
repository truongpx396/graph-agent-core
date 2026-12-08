"""The team channel: where the agent tells a human something happened.

Support's escalations, sales' handoffs and ops' incidents and digests all end by posting here. It is a saga PIVOT: the write it follows (an
escalation, a handoff, an incident) has already committed and is never rolled back because this send fails, so `post` NEVER RAISES; a failed
sink is counted (`agent_team_channel_notify_total{sink,outcome}`, with an alert) instead. The sinks are the adapter's
(`app/adapters/outbound/notify/team_channel.py`: a local file always, Slack when a webhook is configured, the tenant's own connectors, and the tenant's notices for the web
client, specs/034).
"""
from __future__ import annotations

from typing import Protocol

from app.ports.outbound.notices import Severity
from app.ports.slot import Slot


class TeamChannel(Protocol):
    async def post(
        self, channel: str, message: str, *, tenant: str | None = None, domain: str | None = None, severity: Severity = "info", thread_id: str | None = None
    ) -> str:
        """Best-effort notify; returns the confirmation text a tool hands back. `channel` is a free-text label ("support-escalations"), not a
        routing parameter. `tenant` and `domain` (the caller's own, from its ctx and its name, never from a tool argument) are what also send the text to the connectors
        that tenant set up for that domain (docs/CHANNEL_PATTERNS.md 137) and keep it as the tenant's notice; without a tenant only the deployment-wide sinks get it.
        `severity` "critical" is marked wherever it is shown; `thread_id` is the conversation it is about, linked to in Slack and in the web client (CHANNEL_PATTERNS.md 161)."""
        ...


team_channel: Slot[TeamChannel] = Slot("team_channel", TeamChannel)
