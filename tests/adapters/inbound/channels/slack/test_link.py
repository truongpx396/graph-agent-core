"""Slack account linking (app/adapters/inbound/channels/slack/link.py, specs/030): the same rules as Telegram's (CHANNEL_PATTERNS.md 94). The authorization server is replaced by two
functions of `app.adapters.inbound.channels.oauth` (the code exchange and the refresh), whose real behaviour is covered in test_oauth.py and, for Casdoor, in specs/020 research."""
import base64
import json
import time

import pytest
from cryptography.fernet import Fernet

from app.adapters.inbound.channels import oauth
from app.adapters.inbound.channels.oauth import SignInRefusedError, Tokens
from app.adapters.inbound.channels.slack import link as slack_link
from app.adapters.inbound.channels.slack.link import LinkedAuth, LinkFlow, LinkStore
from app.core import metrics
from app.core.config import settings
from tests.adapters.inbound.channels.slack.fakes import FakeRedis, FakeSlack
from tests.conftest import metric_value as _count

KEY = Fernet.generate_key().decode()


def jwt(**claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"h.{body}.s"


def tokens(*, sub="u-1", owner="acme", refresh="r-1", name="Ann Lee", lifetime=3600):
    return Tokens(jwt(sub=sub, owner=owner, name=name), refresh, time.time() + lifetime)


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setattr(settings, "slack_tenant", "acme")
    monkeypatch.setattr(settings, "slack_public_url", "https://slack-bot.example.com")
    monkeypatch.setattr(settings, "slack_link_key", KEY)
    monkeypatch.setattr(settings, "web_auth_issuer", "https://auth.example.com")
    monkeypatch.setattr(settings, "web_auth_audience", "https://api.example.com")
    monkeypatch.setattr(settings, "web_auth_scope", "api:chat")
    monkeypatch.setattr(settings, "slack_link_state_ttl_seconds", 600)


def make_flow(redis=None):
    redis = redis or FakeRedis()
    api = FakeSlack()
    return LinkFlow(LinkStore(redis, KEY), None, api), api, redis  # type: ignore[arg-type]  # the http client is only used by the patched oauth calls


def patch_exchange(monkeypatch, result):
    calls = []

    async def exchange(http, issuer, **kw):
        calls.append(kw)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(oauth, "exchange_code", exchange)
    return calls


class TestTheStore:
    async def test_a_state_works_once_and_only_once_and_is_bound_to_the_slack_user_that_asked(self):
        store = LinkStore(FakeRedis(), KEY)
        state, challenge = await store.begin("U1", "ann")

        first = await store.take_state(state)
        second = await store.take_state(state)

        assert first["user_id"] == "U1" and challenge
        assert second is None

    async def test_a_state_nobody_made_is_nothing(self):
        assert await LinkStore(FakeRedis(), KEY).take_state("guess") is None

    async def test_everything_kept_is_sealed_and_a_link_sealed_with_another_key_is_nothing(self):
        redis = FakeRedis()
        store = LinkStore(redis, KEY)
        await store.save("U1", refresh_token="the-refresh-token", sub="u-1", account="Ann")

        assert all("the-refresh-token" not in raw for raw in redis.kv.values())
        assert (await store.load("U1"))["refresh_token"] == "the-refresh-token"
        assert await LinkStore(redis, Fernet.generate_key().decode()).load("U1") is None

    async def test_the_accounts_slack_users_are_found_by_account_and_forgotten_when_unlinked(self):
        store = LinkStore(FakeRedis(), KEY)
        await store.save("U1", refresh_token="r", sub="u-1", account="Ann")
        await store.save("U2", refresh_token="r", sub="u-1", account="Ann")
        await store.save("U3", refresh_token="r", sub="u-3", account="Bo")

        assert await store.users_for("u-1") == ["U1", "U2"]

        assert await store.delete("U1") is True

        assert await store.users_for("u-1") == ["U2"]
        assert await store.load("U1") is None
        assert await store.delete("U1") is False

    async def test_a_link_is_kept_per_tenant(self, monkeypatch):
        redis = FakeRedis()
        store = LinkStore(redis, KEY)
        await store.save("U1", refresh_token="r", sub="u-1", account="Ann")

        monkeypatch.setattr(settings, "slack_tenant", "other")

        assert await store.load("U1") is None and await store.users_for("u-1") == []


class TestSigningIn:
    async def test_the_login_goes_to_the_authorization_server_with_a_challenge_and_this_bots_return_address(self):
        flow, _, _ = make_flow()

        url = await flow.login("U1", "ann")

        assert url.startswith("https://auth.example.com/")
        assert "client_id=api-acme" in url and "code_challenge=" in url
        assert "redirect_uri=https%3A%2F%2Fslack-bot.example.com%2Fslack%2Flink%2Fcallback" in url

    async def test_the_account_is_named_by_the_display_name_of_a_custom_format_token_not_the_login_name(self, monkeypatch):
        # The chat API's applications issue Casdoor `JWT-Custom` tokens so they carry `roles`: there `name` is the LOGIN name and `displayName` the person's.
        flow, _, _ = make_flow()
        patch_exchange(monkeypatch, Tokens(jwt(sub="u-1", owner="acme", name="ann", displayName="Ann Lee"), "r-1", time.time() + 3600))
        state = parse_state(await flow.login("U1", "ann"))

        ask = await flow.callback("code-1", state)

        assert ask.account == "Ann Lee"

    async def test_the_confirmation_names_both_sides_and_nothing_is_bound_until_it_is_pressed(self, monkeypatch):
        flow, api, redis = make_flow()
        patch_exchange(monkeypatch, tokens())
        state = parse_state(await flow.login("U1", "ann"))

        ask = await flow.callback("code-1", state)

        assert (ask.slack, ask.account) == ("ann", "Ann Lee")
        assert await LinkStore(redis, KEY).load("U1") is None, "someone's login link, signed in by a victim, must not bind the attacker's Slack user"
        assert api.posts == []

        account = await flow.confirm(ask.token)

        assert account == "Ann Lee"
        assert (await LinkStore(redis, KEY).load("U1"))["sub"] == "u-1"
        assert [post["user"] for post in api.posts] == ["U1"], "the person is told in Slack that it worked"
        assert await flow.confirm(ask.token) is None, "a confirmation works once"

    async def test_an_account_of_another_tenant_or_one_without_a_refresh_token_binds_nothing(self, monkeypatch):
        for refused in (tokens(owner="other"), tokens(refresh=""), tokens(sub="")):
            flow, _, redis = make_flow()
            patch_exchange(monkeypatch, refused)
            state = parse_state(await flow.login("U1", "ann"))

            assert await flow.callback("code", state) is None
            assert await LinkStore(redis, KEY).load("U1") is None

    async def test_a_state_used_twice_or_a_code_the_server_refused_binds_nothing(self, monkeypatch):
        flow, _, _ = make_flow()
        patch_exchange(monkeypatch, tokens())
        state = parse_state(await flow.login("U1", "ann"))
        await flow.callback("code", state)

        assert await flow.callback("code", state) is None

        patch_exchange(monkeypatch, SignInRefusedError("credentials"))
        state = parse_state(await flow.login("U1", "ann"))
        refused = _count(metrics.channel_slack_link_total, step="callback", outcome="refused")

        assert await flow.callback("bad", state) is None
        assert _count(metrics.channel_slack_link_total, step="callback", outcome="refused") == refused + 1

    async def test_unlinking_removes_the_link(self):
        flow, _, redis = make_flow()
        await LinkStore(redis, KEY).save("U1", refresh_token="r", sub="u-1", account="Ann")

        assert await flow.unlink("U1") is True
        assert await flow.unlink("U1") is False


def parse_state(url):
    from urllib.parse import parse_qs, urlsplit

    return parse_qs(urlsplit(url).query)["state"][0]


class TestTheLinkedAccountAsTheDoorSeesIt:
    def auth(self, redis):
        return LinkedAuth(None, LinkStore(redis, KEY), "U1"), redis  # type: ignore[arg-type]

    async def test_no_link_is_not_linked(self):
        auth, _ = self.auth(FakeRedis())

        with pytest.raises(SignInRefusedError) as excinfo:
            await auth.sign_in()

        assert excinfo.value.reason == "not_linked"

    async def test_a_fresh_access_token_is_made_from_the_stored_refresh_token_and_the_account_is_its_subject(self, monkeypatch):
        redis = FakeRedis()
        await LinkStore(redis, KEY).save("U1", refresh_token="r-1", sub="not-trusted", account="Ann")
        seen = []

        async def refresh(http, issuer, **kw):
            seen.append(kw["refresh_token"])
            return tokens(sub="u-9", refresh="r-2")

        monkeypatch.setattr(oauth, "refresh_tokens", refresh)
        auth, _ = self.auth(redis)

        assert await auth.sign_in() == "u-9", "what the account is comes from the token the server just made, never from what was stored"
        assert (await auth.headers())["Authorization"].startswith("Bearer ")
        assert seen == ["r-1"]
        assert (await LinkStore(redis, KEY).load("U1"))["refresh_token"] == "r-2", "a rotating server's new refresh token is kept"

    async def test_a_refresh_the_server_refuses_deletes_the_link(self, monkeypatch):
        """A person disabled at the authorization server loses their refresh token at once: the link must not outlive it."""
        redis = FakeRedis()
        store = LinkStore(redis, KEY)
        await store.save("U1", refresh_token="r-1", sub="u-1", account="Ann")

        async def refuse(http, issuer, **kw):
            raise SignInRefusedError("credentials")

        monkeypatch.setattr(oauth, "refresh_tokens", refuse)
        auth, _ = self.auth(redis)
        revoked = _count(metrics.channel_slack_link_total, step="refresh", outcome="revoked")

        with pytest.raises(SignInRefusedError) as excinfo:
            await auth.sign_in()

        assert excinfo.value.reason == "not_linked"
        assert await store.load("U1") is None and await store.users_for("u-1") == []
        assert _count(metrics.channel_slack_link_total, step="refresh", outcome="revoked") == revoked + 1

    async def test_an_authorization_server_that_cannot_be_reached_keeps_the_link(self, monkeypatch):
        redis = FakeRedis()
        store = LinkStore(redis, KEY)
        await store.save("U1", refresh_token="r-1", sub="u-1", account="Ann")

        async def down(http, issuer, **kw):
            raise SignInRefusedError("unavailable")

        monkeypatch.setattr(oauth, "refresh_tokens", down)
        auth, _ = self.auth(redis)

        with pytest.raises(SignInRefusedError) as excinfo:
            await auth.sign_in()

        assert excinfo.value.reason == "unavailable"
        assert await store.load("U1") is not None


class TestRefusingToStart:
    def test_a_bot_that_cannot_complete_a_link_says_what_is_missing(self, monkeypatch):
        monkeypatch.setattr(settings, "slack_public_url", "http://bot.example.com")
        monkeypatch.setattr(settings, "slack_link_key", "not-a-key")
        monkeypatch.setattr(settings, "web_auth_issuer", "")

        with pytest.raises(SystemExit) as excinfo:
            slack_link.check_settings()

        message = str(excinfo.value)
        assert "SLACK_PUBLIC_URL" in message and "SLACK_LINK_KEY" in message and "WEB_AUTH_ISSUER" in message
        assert "not-a-key" not in message

    def test_a_local_address_is_accepted_for_development(self, monkeypatch):
        monkeypatch.setattr(settings, "slack_public_url", "http://localhost:8082")

        slack_link.check_settings()
