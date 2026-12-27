"""What the front door's Caddy routing names agrees with the code it routes to (pattern 98).

`deploy/shared/caddy/gateway.caddyfile` is shared by the development and production Caddyfiles. It names two things that live in code, and a drift in either
only shows when a request arrives: a Telegram path the bot no longer serves is a silent 404 behind a webhook Telegram keeps retrying, and an address
limit authlimit does not define is a 500 on every sign-in.
"""
import json
import re
from pathlib import Path

import pytest

from app.adapters.inbound.channels.slack import link as slack_link
from app.adapters.inbound.channels.slack import server as slack_server
from app.adapters.inbound.channels.telegram.link import CALLBACK_PATH, CONFIRM_PATH
from app.adapters.inbound.channels.telegram.server import WEBHOOK_PATH

REPO = Path(__file__).resolve().parents[2]
GATEWAY_CADDY = (REPO / "deploy" / "shared" / "caddy" / "gateway.caddyfile").read_text(encoding="utf-8")


def test_the_telegram_paths_caddy_routes_are_the_ones_the_bot_serves():
    for path in (WEBHOOK_PATH, CALLBACK_PATH, CONFIRM_PATH):
        assert path in GATEWAY_CADDY, f"gateway.caddyfile does not route {path}, which the Telegram bot serves"


def test_the_slack_paths_caddy_routes_are_the_ones_the_bot_serves():
    for path in (slack_server.COMMANDS_PATH, slack_server.INTERACTIVITY_PATH, slack_link.CALLBACK_PATH, slack_link.CONFIRM_PATH):
        assert path in GATEWAY_CADDY, f"gateway.caddyfile does not route {path}, which the Slack bot serves"


def test_every_address_limit_caddy_asks_authlimit_for_is_one_its_route_table_defines():
    asked = set(re.findall(r"^\s*import address_limit (\w+)\s*$", GATEWAY_CADDY, re.MULTILINE))
    defined = set(json.loads((REPO / "services" / "authlimit" / "routes.json").read_text(encoding="utf-8"))["address_limits"])

    assert asked, "gateway.caddyfile asks for no address limit: the sign-in and the webhooks are unmetered"
    assert asked <= defined, f"gateway.caddyfile asks for {sorted(asked - defined)}, which routes.json does not define"


# The guard that keeps an unclean URL out of the public handlers. It must read the PATH only: `{http.request.uri}` carries the query too, and the way back from
# signing in is `/?code=...&state=...` with an escape or a `//` in it. That was read as unclean, so the page went to the API, which answered "The web client is
# not built here" (ACCESS_PATTERNS.md 84). Run against a real Caddy: the callback gets the page, and the path tricks below still get a 401.
GUARD = re.compile(r"not expression `\{http\.request\.uri\}\.matches\(r\"([^\"]+)\"\)`")


def test_every_public_matcher_carries_the_same_path_only_guard():
    guards = GUARD.findall(GATEWAY_CADDY)

    assert len(guards) == GATEWAY_CADDY.count("not expression"), "a `not expression` in gateway.caddyfile is not the unclean-URL guard this test holds"
    assert len(guards) >= 7, "the page, health, webhook, Telegram and Slack matchers each carry the guard"
    assert len(set(guards)) == 1, f"the public matchers disagree about what an unclean URL is: {sorted(set(guards))}"


@pytest.mark.parametrize(
    "request_uri",
    [
        "/static/a%5c..%5cchat/resume",
        "/static/%2e%2e/chat/stream/queued",
        "/static/..%2fchat/stream/queued",
        "//chat/stream/queued",
        "/static/../chat/resume",
        "/billing/webhooks/../../chat/resume",
        "/static/a\\b",
    ],
)
def test_a_path_with_an_escape_a_backslash_a_dot_segment_or_a_double_slash_is_not_public(request_uri):
    (guard,) = set(GUARD.findall(GATEWAY_CADDY))
    assert re.search(guard, request_uri)


@pytest.mark.parametrize(
    "request_uri",
    [
        "/",
        "/static/assets/index-abc123.js",
        "/health/ready",
        "/?code=abc&state=xyz",
        "/?code=abc&state=xyz&iss=https%3A%2F%2Fauth.localhost%3A8443",
        "/?scope=openid%20profile",
        "/?redirect=https://example.com/a/b",
        "/telegram/link/callback?code=abc&state=https%3A%2F%2Fx",
    ],
)
def test_the_way_back_from_signing_in_is_public_whatever_its_query_holds(request_uri):
    (guard,) = set(GUARD.findall(GATEWAY_CADDY))
    assert not re.search(guard, request_uri)


def test_a_connected_app_callback_on_plain_localhost_is_passed_on_to_the_door():
    """Google accepts a redirect URI on `localhost`; the cookie the flow needs belongs to `api.localhost`. Without this site the way back is a dead end."""
    dev = (REPO / "deploy" / "dev" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    site = dev.split("\nhttps://localhost:8443 {", 1)[1]

    assert "@apps_callback path /v1/apps/oauth/callback\n" in site
    assert "redir @apps_callback https://api.localhost:8443{uri} 303\n" in site
    assert "access_log" not in site and "log {" not in site, "the callback's query holds the sign-in's code"
