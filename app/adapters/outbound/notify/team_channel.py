"""The `TeamChannel` adapter (`app/ports/outbound/notify.py`): team-channel notifications shared by every example domain (ops's
`post_to_team_channel` tool, support/sales's escalation/handoff side
effects) — one implementation instead of three copies.

Default sink is local/offline: appends to `var/team_channel.log` plus a
structured log line. If `SLACK_WEBHOOK_URL` is set, also best-effort POSTs
there, and so to each connector the caller's tenant set up on the Connectors page
for the caller's domain (docs/CHANNEL_PATTERNS.md 137), and keeps it as one of the tenant's notices for the web client (161) — additive, never load-bearing (unlike e.g. TELEGRAM_BOT_TOKEN, which
fails loud on missing config since that channel has no degraded mode).

This is a saga PIVOT transaction: whatever write it follows (an escalation,
a handoff, an incident log) already committed and is never rolled back
just because this send fails — the write is the real source of truth,
still pullable via a list/status tool even if every push here fails.
`agent_team_channel_notify_total{sink,outcome}` is what makes a sustained
run of failed pushes an observable, alertable fact (see
observability/prometheus/alerts.yml) instead of a log line nobody's
watching — this module still never raises on a failed send, by design.
"""
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.core import config, metrics
from app.core.config import SLACK_WEBHOOK_URL
from app.core.slack_text import escape_mrkdwn
from app.ports.outbound.connectors import connector_sink, connector_store
from app.ports.outbound.notices import Severity, notice_store

logger = logging.getLogger(__name__)

_LOG_PATH = Path("var/team_channel.log")
_POST_TIMEOUT_SECONDS = 5


def conversation_link(domain: str | None, thread_id: str | None) -> str:
    """The web client's address of one conversation (`web/src/app/view.ts`), or "" when the deployment has not said where its web client is (PUBLIC_WEB_URL)."""
    base = config.settings.public_web_url.strip().rstrip("/")
    return f"{base}/#/c/{domain}/{thread_id}" if base and domain and thread_id else ""


def outside_text(channel: str, message: str, severity: Severity, link: str) -> str:
    """What Slack and a connector show: a critical notice is marked before anything else, and a notice about a conversation ends with the way to it (CHANNEL_PATTERNS.md 161)."""
    marker = ":rotating_light: *Critical* " if severity == "critical" else ""
    return f"{marker}*[{channel}]* {message}" + (f"\nOpen the conversation: {link}" if link else "")


async def post_to_team_channel(
    channel: str, message: str, *, tenant: str | None = None, domain: str | None = None, severity: Severity = "info", thread_id: str | None = None
) -> str:
    """Best-effort notify — never raises. `channel` is a free-text label
    (e.g. "support-escalations"), not a real Slack channel id — folded into
    the logged/written line rather than used as a routing parameter.

    The local file append is a few sync bytes, cheap enough to stay inline;
    only the Slack webhook POST is actually awaited.
    """
    timestamp = datetime.now(UTC).isoformat()
    line = f"[{timestamp}] [{channel}]{' [critical]' if severity == 'critical' else ''} {message}"
    link = conversation_link(domain, thread_id)

    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_PATH.open("a", encoding="utf-8") as f:  # noqa: ASYNC230 - a few bytes, inline on purpose (see the docstring)
            f.write(line + "\n")
        metrics.agent_team_channel_notify_total.labels(sink="local", outcome="ok").inc()
    except OSError as exc:
        logger.warning(
            "team_channel_local_sink_failed",
            extra={"channel": channel, "error_class": type(exc).__name__},
        )
        metrics.agent_team_channel_notify_total.labels(sink="local", outcome="error").inc()

    # "message" is a reserved stdlib LogRecord attribute (the configured
    # logging raises KeyError on an `extra` key collision) — "text" instead.
    logger.info("team_channel_message", extra={"channel": channel, "text": message, "severity": severity})

    if SLACK_WEBHOOK_URL:
        try:
            async with httpx.AsyncClient(timeout=_POST_TIMEOUT_SECONDS) as client:
                response = await client.post(
                    SLACK_WEBHOOK_URL, json={"text": escape_mrkdwn(outside_text(channel, message, severity, link))}
                )
            response.raise_for_status()
            metrics.agent_team_channel_notify_total.labels(sink="slack", outcome="ok").inc()
        except Exception as exc:  # noqa: BLE001 - additive sink, never blocks the caller
            logger.warning(
                "team_channel_slack_post_failed",
                extra={"channel": channel, "error_class": type(exc).__name__},
            )
            metrics.agent_team_channel_notify_total.labels(sink="slack", outcome="error").inc()

    if tenant:
        await _post_to_connectors(tenant, domain, channel, outside_text(channel, message, severity, link))
        await _keep_notice(tenant, domain, channel, severity, message, thread_id)

    return f"Posted to {channel!r}."


async def _keep_notice(tenant: str, domain: str | None, channel: str, severity: Severity, message: str, thread_id: str | None) -> None:
    """The tenant's notices, for the web client (specs/034). One more sink: it never raises, and a failure is counted like the others."""
    try:
        await notice_store.get().record(tenant, domain, channel, severity, message, thread_id)
        metrics.agent_team_channel_notify_total.labels(sink="notices", outcome="ok").inc()
    except Exception as exc:  # noqa: BLE001 - additive sink, never blocks the caller; counted and alerted (TeamChannelNotifyFailing)
        logger.warning("team_channel_notice_failed", extra={"channel": channel, "error_class": type(exc).__name__})
        metrics.agent_team_channel_notify_total.labels(sink="notices", outcome="error").inc()


async def _post_to_connectors(tenant: str, domain: str | None, channel: str, text: str) -> None:
    """The tenant's own connectors (the Connectors page). Each is its own try: one dead webhook never keeps the others from the notice, and nothing raises (the pivot rule).
    A connector is named by its id in the log, never by its URL."""
    try:
        targets = await connector_store.get().for_delivery(tenant, domain)
    except Exception as exc:  # noqa: BLE001 - additive sink, never blocks the caller; counted and alerted below
        logger.warning("team_channel_connectors_unreadable", extra={"channel": channel, "error_class": type(exc).__name__})
        metrics.agent_team_channel_notify_total.labels(sink="connector", outcome="error").inc()
        return
    for target in targets:
        try:
            await connector_sink.get().deliver(target.kind, target.secret, text)
            metrics.agent_team_channel_notify_total.labels(sink="connector", outcome="ok").inc()
        except Exception as exc:  # noqa: BLE001 - additive sink, never blocks the caller
            logger.warning(
                "team_channel_connector_post_failed",
                extra={"channel": channel, "connector_id": target.id, "connector_kind": target.kind, "error_class": type(exc).__name__},
            )
            metrics.agent_team_channel_notify_total.labels(sink="connector", outcome="error").inc()


class LocalAndSlackTeamChannel:
    """The adapter: `post_to_team_channel` behind the port, looked up at CALL time so a test that patches the module function is seen."""

    async def post(
        self, channel: str, message: str, *, tenant: str | None = None, domain: str | None = None, severity: Severity = "info", thread_id: str | None = None
    ) -> str:
        return await post_to_team_channel(channel, message, tenant=tenant, domain=domain, severity=severity, thread_id=thread_id)
