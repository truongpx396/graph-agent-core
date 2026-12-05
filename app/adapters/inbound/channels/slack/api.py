"""The Slack Web API calls the channel makes (specs/030), in one place. Names and limits are from https://docs.slack.dev, read on 2026-12-05: `chat.postMessage`
(scope `chat:write`) given a user id as `channel` opens a direct message with that person and answers the DM's own channel id and the message's `ts`;
`chat.update` needs that DM channel id (`D...`), not the user id, and the text is at most 4,000 characters; text over 4,000 is truncated by Slack for best results.
`response_url` takes up to five replies within 30 minutes of the click or command that carried it.

Everything a person sees is best-effort: a failed post, update or reply is logged by the error's class (the token is a header, never in a URL, and Slack's error
code is a word like `channel_not_found`) and returned as a failure, never raised, so one bad conversation cannot stop the bot serving the others.
"""
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.slack_text import escape_mrkdwn

logger = logging.getLogger(__name__)

API_BASE = "https://slack.com/api"
RESPONSE_HOST = "hooks.slack.com"
TEXT_LIMIT = 3000  # a `section` block's text; the message's own `text` is a short fallback for notifications
_BUTTON_STYLES = {"approve": "primary", "reject": "danger"}


def mrkdwn(text: str) -> str:
    """What Slack shows for `text` without reading any of it as markup (`<!channel>`, `<url|label>`): escaped, then clipped to a block's limit."""
    escaped = escape_mrkdwn(text)
    if len(escaped) <= TEXT_LIMIT:
        return escaped
    cut = escaped[: TEXT_LIMIT - 1]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:]:
        cut = cut[:amp]  # not half of `&amp;`: Slack would show the fragment
    return cut + "…"


def section(text: str, *, escaped: bool = False) -> dict[str, Any]:
    """A block of text. `escaped` is for text Slack itself gave back (the section of a message this bot posted, which is already escaped): escaping it again would show `&amp;`."""
    return {"type": "section", "text": {"type": "mrkdwn", "text": text[:TEXT_LIMIT] if escaped else mrkdwn(text)}}


def buttons(token: str) -> dict[str, Any]:
    """Approve and Reject. The `value` is the random token, never the subject: what is being approved is looked up server-side (CHANNEL_PATTERNS.md 92)."""
    return {
        "type": "actions",
        "block_id": "approval",
        "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": label}, "style": _BUTTON_STYLES[action], "action_id": action, "value": token}
            for action, label in (("approve", "Approve"), ("reject", "Reject"))
        ],
    }


def link_button(label: str, url: str) -> dict[str, Any]:
    return {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": label}, "url": url, "action_id": "open_link"}]}


class SlackApi:
    def __init__(self, http: httpx.AsyncClient, token: str) -> None:
        self._http = http
        self._token = token

    async def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """The reply of a call Slack accepted (`ok: true`), or None."""
        try:
            reply = await self._http.post(f"{API_BASE}/{method}", json=payload, headers={"Authorization": f"Bearer {self._token}"})
            reply.raise_for_status()
            body = reply.json()
        except Exception as exc:  # noqa: BLE001 - one failed call must not stop the bot serving the other people
            logger.warning("slack_call_failed", extra={"method": method, "error_class": type(exc).__name__})
            return None
        if not isinstance(body, dict) or body.get("ok") is not True:
            error = body.get("error") if isinstance(body, dict) else None
            logger.warning("slack_call_refused", extra={"method": method, "slack_error": error if isinstance(error, str) else "unknown"})
            return None
        return body

    async def post(self, user_id: str, text: str, blocks: list[dict[str, Any]]) -> tuple[str, str] | None:
        """Sends a direct message to a person. Returns (the DM's channel id, the message's ts), which is what `update` needs; None when it did not go."""
        body = await self._call("chat.postMessage", {"channel": user_id, "text": text, "blocks": blocks})
        channel, ts = (body or {}).get("channel"), (body or {}).get("ts")
        return (channel, ts) if isinstance(channel, str) and isinstance(ts, str) else None

    async def update(self, channel: str, ts: str, text: str, blocks: list[dict[str, Any]]) -> bool:
        """Replaces a message. `blocks` is always stated: an update with text alone removes the blocks, and an empty list is how the buttons are taken away."""
        return await self._call("chat.update", {"channel": channel, "ts": ts, "text": text, "blocks": blocks}) is not None

    async def respond(self, response_url: str, text: str, blocks: list[dict[str, Any]] | None = None) -> bool:
        """Answers the person who ran a command or clicked a button, in the conversation they did it in, visible to them alone. The URL came in a signed request, and
        is still only used when it is Slack's own host: a payload field never decides where the bot sends a request."""
        parts = urlsplit(response_url)
        if parts.scheme != "https" or parts.hostname != RESPONSE_HOST or parts.port is not None or parts.username or parts.password:
            logger.warning("slack_response_url_refused")
            return False
        payload: dict[str, Any] = {"response_type": "ephemeral", "replace_original": False, "text": text}
        if blocks is not None:
            payload["blocks"] = blocks
        try:
            reply = await self._http.post(response_url, json=payload)
            reply.raise_for_status()
        except Exception as exc:  # noqa: BLE001 - best-effort, as every reply here
            logger.warning("slack_respond_failed", extra={"error_class": type(exc).__name__})
            return False
        return True
