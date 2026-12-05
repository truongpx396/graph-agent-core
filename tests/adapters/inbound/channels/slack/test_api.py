"""The Slack Web API client and the blocks it sends (app/adapters/inbound/channels/slack/api.py, specs/030). A real `httpx.AsyncClient` over a `MockTransport` stands in for Slack."""
import json

import httpx

from app.adapters.inbound.channels.slack.api import (
    RESPONSE_HOST,
    TEXT_LIMIT,
    SlackApi,
    buttons,
    link_button,
    mrkdwn,
    section,
)


def make_api(handler):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SlackApi(http, "xoxb-secret-token"), http


class TestWhatSlackIsToldToShow:
    def test_a_message_is_never_read_by_slack_as_markup(self):
        """`<!channel>` pings everyone and `<url|label>` is a link: the arguments of a call to approve are written by a model."""
        shown = mrkdwn("send <!channel> & <https://evil.example|your invoice>")

        assert "<" not in shown and ">" not in shown
        assert shown == "send &lt;!channel&gt; &amp; &lt;https://evil.example|your invoice&gt;"

    def test_text_over_a_blocks_limit_is_clipped_without_leaving_half_an_entity(self):
        shown = mrkdwn("&" * (TEXT_LIMIT))

        assert len(shown) <= TEXT_LIMIT
        assert shown.endswith("…")
        assert not shown.removesuffix("…").endswith("&")  # a lone `&` or `&am` would be shown as it is

    def test_text_slack_gave_back_is_not_escaped_again(self):
        assert section("a &amp; b", escaped=True)["text"]["text"] == "a &amp; b"
        assert section("a & b")["text"]["text"] == "a &amp; b"

    def test_the_buttons_carry_the_token_and_nothing_about_what_is_approved(self):
        block = buttons("tok-123")

        assert [(e["action_id"], e["value"], e["style"]) for e in block["elements"]] == [("approve", "tok-123", "primary"), ("reject", "tok-123", "danger")]
        assert "ticket" not in json.dumps(block)

    def test_the_sign_in_button_is_a_link_not_an_action_that_decides_anything(self):
        element = link_button("Sign in", "https://auth.example.com/login")["elements"][0]

        assert element["url"] == "https://auth.example.com/login" and element["action_id"] == "open_link"
        assert "value" not in element


class TestPostingAndUpdating:
    async def test_a_message_to_a_person_answers_the_dm_and_the_message_to_update(self):
        seen = {}

        def handler(request):
            seen["auth"] = request.headers["authorization"]
            seen["url"] = str(request.url)
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"ok": True, "channel": "D123", "ts": "1700.01"})

        api, http = make_api(handler)

        posted = await api.post("U1", "An action needs your approval", [section("x")])
        await http.aclose()

        assert posted == ("D123", "1700.01")
        assert seen["url"] == "https://slack.com/api/chat.postMessage" and seen["body"]["channel"] == "U1"
        assert seen["auth"] == "Bearer xoxb-secret-token"

    async def test_a_message_slack_refuses_is_none_and_the_log_names_slacks_error_not_the_token(self, caplog):
        api, http = make_api(lambda request: httpx.Response(200, json={"ok": False, "error": "channel_not_found"}))

        with caplog.at_level("WARNING"):
            posted = await api.post("U1", "t", [])
        await http.aclose()

        assert posted is None
        assert [getattr(record, "slack_error", None) for record in caplog.records] == ["channel_not_found"]
        assert "xoxb" not in caplog.text and "xoxb" not in repr([record.__dict__ for record in caplog.records])

    async def test_a_network_failure_is_none_and_never_raised_and_never_shows_the_token(self, caplog):
        def handler(request):
            raise httpx.ConnectError("boom xoxb-secret-token")

        api, http = make_api(handler)

        with caplog.at_level("WARNING"):
            posted = await api.post("U1", "t", [])
        await http.aclose()

        assert posted is None
        assert [getattr(record, "error_class", None) for record in caplog.records] == ["ConnectError"]
        assert "xoxb" not in caplog.text and "xoxb" not in repr([record.__dict__ for record in caplog.records])

    async def test_an_update_always_states_its_blocks_so_an_empty_list_is_how_buttons_come_off(self):
        seen = {}

        def handler(request):
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"ok": True})

        api, http = make_api(handler)

        assert await api.update("D123", "1700.01", "Done", [section("Done")])
        await http.aclose()

        assert seen["body"]["channel"] == "D123" and seen["body"]["ts"] == "1700.01" and "blocks" in seen["body"]


class TestReplyingToThePerson:
    async def test_a_reply_goes_to_the_request_url_and_is_visible_to_the_person_alone(self):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["body"] = json.loads(request.content)
            return httpx.Response(200)

        api, http = make_api(handler)

        assert await api.respond(f"https://{RESPONSE_HOST}/commands/T1/1/abc", "Hello")
        await http.aclose()

        assert seen["url"] == f"https://{RESPONSE_HOST}/commands/T1/1/abc"
        assert seen["body"]["response_type"] == "ephemeral" and seen["body"]["replace_original"] is False

    async def test_a_url_that_is_not_slacks_own_host_is_never_requested(self):
        """The payload is signed, but a field of it still never decides where the bot sends a request."""
        requested = []
        api, http = make_api(lambda request: requested.append(str(request.url)) or httpx.Response(200))

        for url in (
            "https://evil.example/commands/T1/1/abc",
            "http://hooks.slack.com/commands/T1/1/abc",
            "https://hooks.slack.com.evil.example/commands/T1/1/abc",
            "https://hooks.slack.com@evil.example/commands/T1/1/abc",
            "https://hooks.slack.com:8443/commands/T1/1/abc",
            "https://user:pw@hooks.slack.com/commands/T1/1/abc",
            "",
        ):
            assert not await api.respond(url, "x"), url
        await http.aclose()

        assert requested == []
