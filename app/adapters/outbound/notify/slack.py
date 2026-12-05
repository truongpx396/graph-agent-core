"""Slack, as a connector's sink: one POST to an incoming-webhook URL (the `ConnectorSink` adapter, `app/ports/outbound/connectors.py`).

The URL is the credential, so it is never put in an exception, a log line or a metric label: a failure is reported by its class and, for HTTP, its status. Redirects
are not followed (a webhook that answers with one is not Slack's), and the timeout is short, because the team channel is called from a tool that is waiting on it.
"""
import httpx

from app.core.slack_text import escape_mrkdwn
from app.ports.outbound.connectors import DeliveryError

POST_TIMEOUT_SECONDS = 5


async def send_webhook(url: str, text: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=POST_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.post(url, json={"text": escape_mrkdwn(text)})
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise DeliveryError(f"Slack answered {exc.response.status_code}") from None
    except httpx.HTTPError as exc:
        raise DeliveryError(f"Slack was not reachable ({type(exc).__name__})") from None


class SlackConnectorSink:
    async def deliver(self, kind: str, secret: str, text: str) -> None:
        if kind != "slack":
            raise DeliveryError(f"no sender for connector kind {kind!r}")
        await send_webhook(secret, text)
