"""The provider layer (providers/oauth.py): how each provider authenticates the client, what counts as a refusal, and that no failure carries
the provider's body."""
import base64
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps.providers import oauth


def _transport(status=200, body=None, seen=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body if body is not None else {"access_token": "t"})
    return httpx.MockTransport(handle)


async def _exchange(provider, transport):
    return await oauth.exchange_code(provider, code="c", redirect_uri="https://x/cb", verifier="v" * 50, client_id="id", client_secret="sec",
                                     transport=transport, timeout=5)


async def test_a_body_client_sends_its_secret_in_the_form_and_its_verifier():
    seen: list[httpx.Request] = []
    await _exchange("google", _transport(seen=seen))

    form = parse_qs(seen[0].content.decode())
    assert form["client_secret"] == ["sec"] and form["code_verifier"] == ["v" * 50] and "authorization" not in seen[0].headers


async def test_a_basic_client_sends_its_secret_as_http_basic_never_in_the_form():
    seen: list[httpx.Request] = []
    await _exchange("notion", _transport(seen=seen))

    assert seen[0].headers["authorization"] == "Basic " + base64.b64encode(b"id:sec").decode()
    assert "client_secret" not in seen[0].content.decode() and "code_verifier" not in seen[0].content.decode()


@pytest.mark.parametrize(
    ("status", "body", "failure"),
    [(400, {"error": "invalid_grant"}, "refused"), (200, {"ok": False, "error": "invalid_code"}, "refused"), (503, {}, "unavailable"), (200, ["no"], "refused")],
)
async def test_a_refusal_or_an_outage_is_a_failure_class_with_no_body(status, body, failure):
    with pytest.raises(oauth.ProviderError) as failed:
        await _exchange("slack", _transport(status, body))

    assert failed.value.failure == failure and "invalid" not in str(failed.value)


async def test_no_answer_is_unavailable():
    def boom(request):
        raise httpx.ConnectTimeout("timed out")

    with pytest.raises(oauth.ProviderError) as failed:
        await _exchange("google", httpx.MockTransport(boom))
    assert failed.value.failure == "unavailable"


def test_slack_puts_a_persons_scopes_in_user_scope_with_commas():
    url = oauth.authorize_url("slack", client_id="id", redirect_uri="https://x/cb", scopes=("search:read", "chat:write"), state="s", verifier="v",
                              user_scopes=True)
    params = parse_qs(urlsplit(url).query)
    assert params["user_scope"] == ["search:read,chat:write"] and "scope" not in params and "code_challenge" not in params


async def test_revoke_says_confirmed_failed_or_not_possible():
    kwargs = {"token": "t", "client_id": "id", "client_secret": "s", "timeout": 5}
    assert await oauth.revoke("google", transport=_transport(200), **kwargs) is True
    assert await oauth.revoke("google", transport=_transport(400), **kwargs) is False
    assert await oauth.revoke("facebook", transport=_transport(200), **kwargs) is None
