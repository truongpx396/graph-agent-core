"""Who sent a request to the Slack bot: Slack, and only for the body it signed, just now (specs/030).

Slack signs every request it makes to the bot's address: `X-Slack-Signature` is `v0=` and the hex HMAC-SHA256, keyed with the app's signing secret, of
`v0:<X-Slack-Request-Timestamp>:<the raw body>` (https://docs.slack.dev/authentication/verifying-requests-from-slack, read 2026-12-05). Nothing else proves a
request came from Slack, since the address is public and the route cannot sit behind the front door (Slack holds no token). Three rules, each a test:

- **The raw body, as it arrived.** A parsed and re-encoded form is a different string and fails the check; a check on anything but the bytes signed proves nothing.
- **A time window.** Slack's page says to refuse a timestamp more than five minutes from local time, which is what stops a captured request from being replayed later.
- **A constant-time comparison**, and a refusal that says nothing about which part failed.

The page lists the request kinds that carry the signature (events, shortcuts, slash commands) and does not name button clicks among them; Slack's own SDKs verify every
HTTP request the same way, and this module is used for both. That has not been seen against a real click (specs/030, "Not verified").
"""
import hashlib
import hmac
import time

SIGNATURE_HEADER = "x-slack-signature"
TIMESTAMP_HEADER = "x-slack-request-timestamp"
MAX_AGE_SECONDS = 5 * 60
_VERSION = "v0"


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The signature Slack would send: used by `verify`, and by tests that must build a request Slack would have made."""
    base = f"{_VERSION}:{timestamp}:".encode() + body
    return f"{_VERSION}=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


def verify(secret: str, timestamp: str | None, signature: str | None, body: bytes, *, now: float | None = None) -> bool:
    """True only for a request signed with `secret`, for exactly this body, within the window. An empty secret verifies nothing (a bot without one refuses to start,
    and this refuses anyway: an HMAC keyed with nothing is a signature anybody can make)."""
    if not secret or not timestamp or not signature:
        return False
    try:
        sent_at = int(timestamp)
    except ValueError:
        return False
    if abs((time.time() if now is None else now) - sent_at) > MAX_AGE_SECONDS:
        return False
    return hmac.compare_digest(signature.encode(), sign(secret, timestamp, body).encode())
