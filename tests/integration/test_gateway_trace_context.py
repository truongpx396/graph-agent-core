"""The shared front-door routing (deploy/shared/caddy/gateway.caddyfile) and trace context, on the Caddy image the stack runs: what a client
sends never gets past the door, and on a checked route the door's own reaches both the check and the API (specs/024).

One container: every upstream the routing names resolves to it, and each answers with the headers it was sent."""
import time
from pathlib import Path

import httpx
import pytest
import yaml

from tests.containers import _require_docker

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
CHOSEN = "0af7651916cd43dd8448eb211c80319c"
FORGED = {"traceparent": f"00-{CHOSEN}-b7ad6b7169203331-01", "tracestate": "a=b", "baggage": "user=mallory"}

# The check answers with the context IT was sent as the identity, which a checked route copies to the upstream: so one reply shows both.
_ENTRY = """{
	auto_https off
}
(api_proxy) {
	reverse_proxy localhost:9000
}
(web_proxy) {
	reverse_proxy localhost:9000
}
(telegram_proxy) {
	reverse_proxy localhost:9000
}
(slack_proxy) {
	reverse_proxy localhost:9000
}
import /shared/gateway.caddyfile
:8081 {
	import api_site
}
:8082 {
	import mcp_site
}
:8083 {
	import auth_site
}
:8000, :9000 {
	respond "sent=[{http.request.header.traceparent}{http.request.header.tracestate}{http.request.header.baggage}] check=[{http.request.header.X-Internal-Identity}]"
}
:8080 {
	header X-Internal-Identity "{http.request.header.traceparent}"
	respond 200
}
"""


@pytest.fixture(scope="module")
def door(tmp_path_factory):
    _require_docker("the front door's Caddy")
    from testcontainers.core.container import DockerContainer

    entry = tmp_path_factory.mktemp("door") / "Caddyfile"
    entry.write_text(_ENTRY, encoding="utf-8")
    image = yaml.safe_load((REPO / "deploy" / "dev" / "gateway.yml").read_text(encoding="utf-8"))["services"]["caddy-gateway"]["image"]
    container = (
        DockerContainer(image)
        .with_volume_mapping(str(REPO / "deploy" / "shared" / "caddy"), "/shared", mode="ro")
        .with_volume_mapping(str(entry), "/etc/caddy/Caddyfile", mode="ro")
        .with_exposed_ports(8081, 8082, 8083)
        .with_kwargs(extra_hosts=dict.fromkeys(("authlimit", "casdoor", "mcp-gateway"), "127.0.0.1"))
    )
    container.start()
    try:
        sites = {name: f"http://{container.get_container_host_ip()}:{container.get_exposed_port(port)}" for name, port in (("api", 8081), ("mcp", 8082), ("auth", 8083))}
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{sites['api']}/health", trust_env=False).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            assert time.monotonic() < deadline, container.get_logs()
            time.sleep(0.2)
        yield sites
    finally:
        container.stop()


def _ask(url: str, method: str = "GET") -> tuple[str, str]:
    """(the trace headers the upstream was sent, the context the check was sent) for one request carrying a forged one."""
    text = httpx.request(method, url, headers=FORGED, trust_env=False).raise_for_status().text
    sent, check = text.removeprefix("sent=[").removesuffix("]").split("] check=[")
    return sent, check


def test_on_a_checked_route_the_door_starts_the_trace_and_the_check_and_the_api_share_it(door):
    sent, check = _ask(f"{door['api']}/chat/stream/queued", "POST")
    assert sent.startswith("00-") and CHOSEN not in sent and "mallory" not in sent
    assert check == sent


@pytest.mark.parametrize(
    ("site", "method", "path"),
    [
        ("api", "GET", "/"),
        ("api", "GET", "/health"),
        ("api", "POST", "/billing/webhooks/polar"),
        ("api", "POST", "/telegram/webhook"),
        ("api", "POST", "/slack/commands"),
        ("api", "POST", "/slack/interactivity"),
        ("api", "GET", "/slack/link/callback"),
        ("api", "POST", "/slack/link/confirm"),
        ("api", "OPTIONS", "/chat/stream/queued"),
        ("mcp", "POST", "/ecorp/mcp"),
        ("auth", "POST", "/api/login"),
        ("auth", "GET", "/"),
    ],
)
def test_no_route_passes_a_clients_trace_context_on(door, site, method, path):
    sent, _check = _ask(f"{door[site]}{path}", method)
    assert sent == ""
