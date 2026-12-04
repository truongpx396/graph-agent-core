"""The Slack sender (specs/029): the webhook URL is a credential, so no failure may carry it, and a redirect is not followed."""
import httpx
import pytest

from app.adapters.outbound.notify import slack
from app.ports.outbound.connectors import DeliveryError

URL = "https://hooks.slack.com/services/T0000/B0000/SECRETSECRET"


def _client_with(monkeypatch, handler):
    real = httpx.AsyncClient
    seen = {}

    def make(**kwargs):
        seen.update(kwargs)
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(slack.httpx, "AsyncClient", make)
    return seen


async def test_a_message_is_posted_as_slack_text_to_the_url(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, text="ok")

    seen = _client_with(monkeypatch, handler)

    await slack.SlackConnectorSink().deliver("slack", URL, "hello")

    assert str(requests[0].url) == URL and requests[0].content == b'{"text":"hello"}'
    assert seen["follow_redirects"] is False


async def test_a_refusal_names_the_status_and_never_the_url(monkeypatch):
    _client_with(monkeypatch, lambda request: httpx.Response(404, text="no_service"))

    with pytest.raises(DeliveryError) as raised:
        await slack.send_webhook(URL, "hello")

    assert "404" in str(raised.value) and "SECRET" not in str(raised.value) and "hooks.slack.com" not in str(raised.value)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__, "the original error's text holds the URL"


async def test_an_unreachable_slack_names_the_failure_class_and_never_the_url(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("could not reach https://hooks.slack.com/services/T0000/B0000/SECRETSECRET")

    _client_with(monkeypatch, handler)

    with pytest.raises(DeliveryError) as raised:
        await slack.send_webhook(URL, "hello")

    assert "ConnectError" in str(raised.value) and "SECRET" not in str(raised.value)


async def test_a_redirect_is_a_failure_not_a_second_request(monkeypatch):
    _client_with(monkeypatch, lambda request: httpx.Response(302, headers={"location": "http://169.254.169.254/"}))

    with pytest.raises(DeliveryError):
        await slack.send_webhook(URL, "hello")


async def test_an_unknown_kind_has_no_sender():
    with pytest.raises(DeliveryError):
        await slack.SlackConnectorSink().deliver("pagerduty", "x", "hello")
