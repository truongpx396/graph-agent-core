"""No credential leaves a full connect (specs/038 FR-020): known token shapes go through every path, and none appears in a return value, a
log record or an error's text. A provider that echoes the token in its error body is the case that motivates it."""
import logging
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps import flows
from connected_apps.host import Identity
from connected_apps.providers import (
    CHECK_SECRET,
    IDENTIFY,
    AccountInfo,
    SecretRefusedError,
)
from connected_apps.scrub import REDACTED, get_logger, scrub
from tests import memory

LAN = Identity(tenant="t1", principal="lan", can_manage_team=False)
# Assembled at run time: a whole token-shaped literal trips the host's secret scanning (packages/billing's tests do the same).
SLACK_USER = "xox" + "p-1234567890-1234567890-abcdefFAKE"
SLACK_BOT = "xox" + "b-1234567890-abcdefghijklFAKE"
SLACK_EXPIRING, SLACK_REFRESH = "xox" + "e.xoxp-1-Mi0yLTEyMzQ1FAKE", "xox" + "e-1-My0xLTEyMzQ1FAKE"
NOTION_ACCESS, NOTION_REFRESH = "ntn" + "_0123456789abcdefghijFAKE", "nrt" + "_0123456789abcdefghijFAKE"
TOKENS = [memory.GOOGLE_ACCESS, memory.GOOGLE_REFRESH, memory.TELEGRAM_TOKEN, SLACK_USER, SLACK_BOT, SLACK_EXPIRING, SLACK_REFRESH, NOTION_ACCESS, NOTION_REFRESH]


def _leaks(text: str) -> list[str]:
    return [token for token in TOKENS if token in text]


@pytest.mark.parametrize("token", TOKENS)
def test_every_known_shape_is_scrubbed(token):
    assert scrub(f"provider said: {token} was refused") == f"provider said: {REDACTED} was refused"


@pytest.mark.parametrize(
    "text",
    ["access_token=abc.def&x=1", '"refresh_token": "anything at all"', "Authorization: Bearer abc.def-ghi", "code=4/0AbcDef&state=s",
     f"HTTP Request: GET https://api.telegram.org/bot{memory.TELEGRAM_TOKEN}/getMe"],
)
def test_a_token_in_a_url_a_json_body_or_a_header_is_scrubbed(text):
    assert REDACTED in scrub(text) and "abc.def" not in scrub(text) and "anything at all" not in scrub(text) and _leaks(scrub(text)) == []


def test_a_package_loggers_records_are_scrubbed_whoever_formats_them(caplog):
    with caplog.at_level(logging.INFO, logger="connected_apps.anything"):
        get_logger("connected_apps.anything").info("refused %s and %s", memory.GOOGLE_REFRESH, SLACK_BOT)

    assert caplog.records and _leaks(caplog.text) == []


async def test_nothing_of_a_full_oauth_connect_leaks_even_when_the_provider_echoes_the_token(monkeypatch, caplog):
    def provider(request):
        if b"refused" in request.content:
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": f"{memory.GOOGLE_REFRESH} {SLACK_USER}"})
        return httpx.Response(200, json={"access_token": memory.GOOGLE_ACCESS, "refresh_token": memory.GOOGLE_REFRESH, "expires_in": 60})

    async def identify(tokens, transport, timeout):
        return AccountInfo("sub-1", "lan@example.com", ("mail.read",), tokens["refresh_token"], tokens["access_token"], datetime.now(UTC))

    monkeypatch.setitem(IDENTIFY, "mail", identify)
    memory.configure(monkeypatch, transport=httpx.MockTransport(provider))
    seen: list[str] = []
    with caplog.at_level(logging.DEBUG):
        for code in ("good", "refused"):
            start = await flows.start_connect(LAN, "mail", "personal", "/#/apps/mail")
            state = parse_qs(urlsplit(start.authorize_url).query)["state"][0]
            done = await flows.complete_connect({"state": state, "code": code}, start.cookie)
            seen += [start.authorize_url, done.redirect(), repr(done)]

    assert _leaks("\n".join(seen)) == []
    assert _leaks(caplog.text) == []


async def test_nothing_of_a_refused_secret_leaks(monkeypatch, caplog):
    async def check(secret, transport, timeout):
        raise SecretRefusedError("Telegram did not accept this bot token.")

    monkeypatch.setitem(CHECK_SECRET, "bot", check)
    memory.configure(monkeypatch)
    with caplog.at_level(logging.DEBUG), pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(LAN, "bot", "personal", memory.TELEGRAM_TOKEN)

    assert _leaks(str(refused.value) + repr(refused.value) + caplog.text) == []
