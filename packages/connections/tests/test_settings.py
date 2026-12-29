"""The settings refuse what cannot work, and never repeat a secret they refused."""
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from connected_apps.catalog import (
    AppDefinition,
    OAuth2Method,
    SecretMethod,
    is_configured,
)
from connected_apps.settings import ConnectedAppsSettings

KEY = Fernet.generate_key().decode()


def _settings(**values) -> ConnectedAppsSettings:
    return ConnectedAppsSettings(_env_file=None, **values)


def test_the_defaults_offer_nothing():
    settings = _settings()

    assert settings.enabled_app_ids == [] and settings.keys == [] and settings.redirect_uri == ""
    assert settings.client_for("google") is None


def test_keys_are_read_newest_first_and_a_bad_one_is_named_by_position_not_value():
    newer = Fernet.generate_key().decode()
    assert _settings(connected_apps_keys=f" {newer} , {KEY} ").keys == [newer, KEY]

    half = KEY[:20]
    with pytest.raises(ValidationError) as refused:
        _settings(connected_apps_keys=f"{KEY},{half}")

    assert "key 2 is not a Fernet key" in str(refused.value)
    assert half not in str(refused.value)


@pytest.mark.parametrize("value", ["Gmail", "gmail,google drive", "gmail;notion"])
def test_an_app_list_entry_that_is_not_an_id_is_refused(value):
    with pytest.raises(ValidationError, match="CONNECTED_APPS_ENABLED"):
        _settings(connected_apps_enabled=value)


@pytest.mark.parametrize(
    ("value", "redirect"),
    [
        ("https://api.example.com/", "https://api.example.com/v1/apps/oauth/callback"),
        ("https://api.localhost:8443", "https://api.localhost:8443/v1/apps/oauth/callback"),
        ("http://localhost:8000", "http://localhost:8000/v1/apps/oauth/callback"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000/v1/apps/oauth/callback"),
    ],
)
def test_the_public_url_gives_the_redirect_uri(value, redirect):
    assert _settings(connected_apps_public_url=value).redirect_uri == redirect


@pytest.mark.parametrize("value", ["http://api.example.com", "ftp://x", "api.example.com", "http://localhost.evil.com"])
def test_a_public_url_that_is_not_https_is_refused_off_this_machine(value):
    with pytest.raises(ValidationError, match="CONNECTED_APPS_PUBLIC_URL"):
        _settings(connected_apps_public_url=value)


def test_a_provider_client_needs_both_halves():
    assert _settings(google_oauth_client_id="id").client_for("google") is None
    client = _settings(google_oauth_client_id="id", google_oauth_client_secret="s").client_for("google")
    assert client is not None and client[0] == "id" and client[1].get_secret_value() == "s"


OAUTH_APP = AppDefinition(
    id="mail", name="Mail", category="Communication", description="", logo="mail.svg", tool_prefix="MAIL_",
    method=OAuth2Method(provider="google", scopes=()), scopes_allowed=frozenset({"personal"}), tools=(),
)
SECRET_APP = AppDefinition(
    id="chat", name="Chat", category="Communication", description="", logo="chat.svg", tool_prefix="CHAT_",
    method=SecretMethod(field_label="Bot token", help=""), scopes_allowed=frozenset({"team"}), tools=(),
)
READY = {
    "connected_apps_enabled": "mail,chat", "connected_apps_keys": KEY, "connected_apps_public_url": "https://api.example.com",
    "google_oauth_client_id": "id", "google_oauth_client_secret": "s",
}


def test_an_app_is_configured_when_listed_keyed_and_its_client_and_return_address_are_set():
    assert is_configured(OAUTH_APP, _settings(**READY)) and is_configured(SECRET_APP, _settings(**READY))


@pytest.mark.parametrize("missing", ["connected_apps_enabled", "connected_apps_keys", "connected_apps_public_url", "google_oauth_client_secret"])
def test_an_oauth_app_missing_any_part_is_not_configured(missing):
    assert not is_configured(OAUTH_APP, _settings(**{**READY, missing: ""}))


def test_a_secret_app_needs_no_client_or_return_address():
    assert is_configured(SECRET_APP, _settings(connected_apps_enabled="chat", connected_apps_keys=KEY))
    assert not is_configured(SECRET_APP, _settings(connected_apps_enabled="chat"))


def test_an_app_that_cannot_run_over_googles_mcp_servers_is_refused_not_ignored():
    assert _settings().google_mcp_app_ids == frozenset() and _settings(connected_apps_google_mcp=" gmail ,").google_mcp_app_ids == {"gmail"}
    with pytest.raises(ValidationError, match="only gmail, googlecalendar, googledocs, googledrive, googlesheets can run over"):
        _settings(connected_apps_google_mcp="gmail,googleslides")
