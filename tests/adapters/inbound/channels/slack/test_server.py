"""The Slack bot's listener (app/adapters/inbound/channels/slack/server.py, specs/030): nothing is read as a command or a click unless Slack signed exactly this body just now for this
bot's workspace, and the pages a login returns to say only what is safe to say."""
import json
import time
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from app.adapters.inbound.channels.slack import server, signature
from app.adapters.inbound.channels.slack.link import (
    CALLBACK_PATH,
    CONFIRM_PATH,
    ToConfirm,
)
from app.core import metrics
from app.core.config import settings
from tests.conftest import metric_value as _count

SECRET = "slack-signing-secret-for-the-tests"


class Handler:
    def __init__(self, *, fails=False):
        self.commands = []
        self.interactions = []
        self.fails = fails

    async def on_command(self, form):
        if self.fails:
            raise RuntimeError("boom")
        self.commands.append(form)

    async def on_interaction(self, payload):
        self.interactions.append(payload)


class Linker:
    def __init__(self, ask=None, account="Ann Lee"):
        self.ask = ask
        self.account = account
        self.callbacks = []
        self.confirms = []

    async def callback(self, code, state):
        self.callbacks.append((code, state))
        return self.ask

    async def confirm(self, token):
        self.confirms.append(token)
        return self.account


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "slack_signing_secret", SECRET)
    monkeypatch.setattr(settings, "slack_team_id", "T1")


def make_client(handler=None, linker=None):
    handler = handler or Handler()
    return TestClient(server.build_app(handler, linker or Linker())), handler


def signed(path, body: bytes, *, secret=SECRET, stamp=None, content_type="application/x-www-form-urlencoded"):
    stamp = str(int(time.time())) if stamp is None else stamp
    return {
        "url": path,
        "content": body,
        "headers": {"content-type": content_type, signature.TIMESTAMP_HEADER: stamp, signature.SIGNATURE_HEADER: signature.sign(secret, stamp, body)},
    }


def command(**fields):
    form = {"team_id": "T1", "user_id": "U1", "text": "approvals", "response_url": "https://hooks.slack.com/commands/T1/1/abc", "command": "/agent", **fields}
    return urllib.parse.urlencode(form).encode()


def interaction(payload):
    return urllib.parse.urlencode({"payload": json.dumps(payload)}).encode()


class TestACommand:
    def test_a_signed_command_is_acknowledged_at_once_and_handed_over(self):
        client, handler = make_client()
        accepted = _count(metrics.channel_slack_request_total, kind="command", outcome="accepted")

        reply = client.post(**signed(server.COMMANDS_PATH, command()))

        assert reply.status_code == 200 and reply.content == b""
        assert handler.commands == [{"team_id": "T1", "user_id": "U1", "text": "approvals", "response_url": "https://hooks.slack.com/commands/T1/1/abc", "command": "/agent"}]
        assert _count(metrics.channel_slack_request_total, kind="command", outcome="accepted") == accepted + 1

    @pytest.mark.parametrize("case", ["another secret", "an altered body", "a stale request", "no signature"])
    def test_a_request_that_is_not_slacks_is_refused_and_never_read_as_a_command(self, case):
        client, handler = make_client()
        request = signed(server.COMMANDS_PATH, command(), secret="someone-elses-secret-000000" if case == "another secret" else SECRET)
        if case == "an altered body":
            request["content"] = command(text="login")
        if case == "a stale request":
            request = signed(server.COMMANDS_PATH, command(), stamp=str(int(time.time()) - 3600))
        if case == "no signature":
            del request["headers"][signature.SIGNATURE_HEADER]
        before = _count(metrics.channel_slack_request_total, kind="command", outcome="bad_signature")

        reply = client.post(**request)

        assert reply.status_code == 401 and handler.commands == []
        assert _count(metrics.channel_slack_request_total, kind="command", outcome="bad_signature") == before + 1

    def test_a_command_signed_for_another_workspace_is_told_so_and_never_handled(self):
        """The app can be installed in a workspace that is not this bot's: it signs with the same secret."""
        client, handler = make_client()
        before = _count(metrics.channel_slack_request_total, kind="command", outcome="wrong_workspace")

        reply = client.post(**signed(server.COMMANDS_PATH, command(team_id="T999")))

        assert reply.json()["response_type"] == "ephemeral" and "not set up for your workspace" in reply.json()["text"]
        assert handler.commands == []
        assert _count(metrics.channel_slack_request_total, kind="command", outcome="wrong_workspace") == before + 1

    def test_a_command_with_no_user_or_no_reply_address_is_invalid(self):
        client, handler = make_client()

        assert client.post(**signed(server.COMMANDS_PATH, command(user_id=""))).status_code == 400
        assert client.post(**signed(server.COMMANDS_PATH, command(response_url=""))).status_code == 400
        assert handler.commands == []

    def test_work_that_fails_after_the_acknowledgement_is_counted_and_logged_by_class(self, caplog):
        client, _ = make_client(Handler(fails=True))
        before = _count(metrics.channel_slack_request_total, kind="command", outcome="error")

        with caplog.at_level("WARNING"):
            reply = client.post(**signed(server.COMMANDS_PATH, command()))

        assert reply.status_code == 200
        assert _count(metrics.channel_slack_request_total, kind="command", outcome="error") == before + 1
        assert [getattr(record, "error_class", None) for record in caplog.records] == ["RuntimeError"]


class TestAClick:
    PAYLOAD = {"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"}, "actions": [{"action_id": "approve", "value": "tok"}]}

    def test_a_signed_click_is_acknowledged_and_handed_over_parsed(self):
        client, handler = make_client()

        reply = client.post(**signed(server.INTERACTIVITY_PATH, interaction(self.PAYLOAD)))

        assert reply.status_code == 200
        assert handler.interactions == [self.PAYLOAD]

    def test_a_click_that_is_not_slacks_is_refused_and_decides_nothing(self):
        client, handler = make_client()
        request = signed(server.INTERACTIVITY_PATH, interaction(self.PAYLOAD), secret="someone-elses-secret-000000")

        assert client.post(**request).status_code == 401
        assert handler.interactions == []

    def test_a_click_for_another_workspace_is_acknowledged_and_ignored(self):
        client, handler = make_client()

        reply = client.post(**signed(server.INTERACTIVITY_PATH, interaction({**self.PAYLOAD, "team": {"id": "T999"}})))

        assert reply.status_code == 200 and handler.interactions == []

    @pytest.mark.parametrize("body", [b"payload=not-json", b"other=1", b"payload=%5B1%5D"], ids=["not json", "no payload", "not an object"])
    def test_a_body_that_is_not_a_click_is_invalid(self, body):
        client, handler = make_client()
        before = _count(metrics.channel_slack_request_total, kind="interaction", outcome="invalid")

        reply = client.post(**signed(server.INTERACTIVITY_PATH, body))

        assert reply.status_code == 400 and handler.interactions == []
        assert _count(metrics.channel_slack_request_total, kind="interaction", outcome="invalid") == before + 1

    def test_a_body_larger_than_any_click_is_refused_unread(self):
        client, handler = make_client()

        reply = client.post(**signed(server.INTERACTIVITY_PATH, b"payload=" + b"x" * (server._MAX_BODY_BYTES + 1)))

        assert reply.status_code == 401 and handler.interactions == []


class TestTheLinkPages:
    def test_the_confirmation_names_both_sides_and_escapes_what_it_shows(self):
        hostile = "<script>alert(1)</script>"
        ask = ToConfirm(token="t'\"><x", slack=hostile, account=hostile)
        client, _ = make_client(linker=Linker(ask))

        page = client.get(CALLBACK_PATH, params={"code": "c", "state": "s"})

        assert page.status_code == 200
        assert "<script>" not in page.text and "&lt;script&gt;" in page.text
        assert "value='t&#x27;&quot;&gt;&lt;x'" in page.text
        assert f"action='{CONFIRM_PATH}'" in page.text

    def test_the_pages_are_not_cached_not_framed_and_send_no_referrer(self):
        client, _ = make_client(linker=Linker(ToConfirm("t", "ann", "Ann")))

        headers = client.get(CALLBACK_PATH, params={"code": "c", "state": "s"}).headers

        assert headers["cache-control"] == "no-store" and headers["referrer-policy"] == "no-referrer" and headers["x-frame-options"] == "DENY"
        assert "default-src 'none'" in headers["content-security-policy"]

    @pytest.mark.parametrize("query", [{}, {"code": "c"}, {"state": "s"}, {"error": "access_denied", "code": "c", "state": "s"}])
    def test_a_return_without_a_code_and_a_state_or_with_an_error_binds_nothing(self, query):
        linker = Linker(ToConfirm("t", "ann", "Ann"))
        client, _ = make_client(linker=linker)

        page = client.get(CALLBACK_PATH, params=query)

        assert page.status_code == 400 and linker.callbacks == []

    def test_a_return_the_flow_refuses_is_a_plain_page(self):
        client, _ = make_client(linker=Linker(None))

        page = client.get(CALLBACK_PATH, params={"code": "c", "state": "s"})

        assert page.status_code == 400 and "/agent login" in page.text

    def test_pressing_confirm_links_and_names_the_account_escaped(self):
        linker = Linker(account="<b>Ann</b>")
        client, _ = make_client(linker=linker)

        page = client.post(CONFIRM_PATH, content=b"token=abc", headers={"content-type": "application/x-www-form-urlencoded"})

        assert linker.confirms == ["abc"]
        assert page.status_code == 200 and "&lt;b&gt;Ann&lt;/b&gt;" in page.text

    def test_a_confirmation_the_flow_refuses_is_a_plain_page(self):
        client, _ = make_client(linker=Linker(account=None))

        assert client.post(CONFIRM_PATH, content=b"token=abc", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 400


def test_no_documentation_or_schema_route_is_served():
    client, _ = make_client()

    assert all(client.get(path).status_code == 404 for path in ("/docs", "/redoc", "/openapi.json"))
