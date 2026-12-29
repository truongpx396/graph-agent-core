"""The package's own settings (specs/038 data-model.md, "The package's host seam").

A host's settings class may inherit this one (the agent app's `Settings` does, beside `BillingSettings`), so every variable is defined
once, here, with its default and its check. The package never builds an instance at import: `configure()` takes one, or reads the
environment then, so a bad value fails start-up where the host chose to start, not on an import.

Imports nothing from the host (tests/test_boundary.py).
"""
import re
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["google", "notion", "slack", "x", "facebook"]

_APP_ID = re.compile(r"^[a-z][a-z0-9]{0,31}$")
# The Google apps whose tools can run over Google's MCP servers so far (`providers/google/`; a test holds the two equal).
GOOGLE_MCP_APPS = frozenset({"gmail", "googlecalendar", "googledrive", "googlesheets", "googledocs"})
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


class ConnectedAppsSettings(BaseSettings):
    # `hide_input_in_errors`: this class holds sealing keys and OAuth client secrets, and a settings error is printed at start-up to a terminal or a
    # container log. The error still names the field and the rule; it never repeats the value.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # Which apps this deployment offers, by catalog id. An id the catalog does not know is ignored (a newer deployment's list on an older package
    # must not stop it starting); an id that is not even shaped like one is refused.
    connected_apps_enabled: str = ""
    # Fernet keys, comma separated, NEWEST FIRST. The first seals; every key opens what it sealed, so rotating is "put the new one first, keep the
    # old one until nothing is sealed with it" (a row records the id of the key that sealed it). Empty means no app can be connected.
    connected_apps_keys: SecretStr = SecretStr("")
    # The public base a provider redirects back to: `<it>/v1/apps/oauth/callback`. https, except on this machine.
    connected_apps_public_url: str = ""
    # How long a started connect waits for its callback. The flow is single use either way.
    connected_apps_flow_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    connected_apps_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    # A tool result is scrubbed, then cut to this many characters, before the model sees it.
    connected_apps_result_max_chars: int = Field(default=12_000, ge=1_000, le=100_000)

    # One OAuth client per provider. The five Google apps share one client (each asks for its own scopes); it is separate from the mail
    # watcher's GMAIL_* credential, which reads one shared mailbox and must not become a person's.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr = SecretStr("")
    # Google apps whose tools call Google's MCP server instead of its REST API, which Google closes to AI agents on 2027-02-01 (research.md R16).
    # The OAuth client must be marked as an agent's and the server enabled in its project first, so it is off until an operator has done both.
    connected_apps_google_mcp: str = ""
    notion_oauth_client_id: str = ""
    notion_oauth_client_secret: SecretStr = SecretStr("")
    # The Slack app that both Slack apps install; separate from specs/030's SLACK_BOT_TOKEN, which is the deployment's own approvals bot.
    slack_oauth_client_id: str = ""
    slack_oauth_client_secret: SecretStr = SecretStr("")
    x_oauth_client_id: str = ""
    x_oauth_client_secret: SecretStr = SecretStr("")
    facebook_app_id: str = ""
    facebook_app_secret: SecretStr = SecretStr("")

    @field_validator("connected_apps_enabled")
    @classmethod
    def _app_ids_are_ids(cls, value: str) -> str:
        bad = [index for index, app in enumerate(_split(value), start=1) if not _APP_ID.match(app)]
        if bad:
            raise ValueError(f"CONNECTED_APPS_ENABLED: entry {bad[0]} is not an app id (lower-case letters and digits)")
        return value

    @field_validator("connected_apps_google_mcp")
    @classmethod
    def _apps_can_run_over_mcp(cls, value: str) -> str:
        """Refused, not ignored: whoever lists an app here has to know that it did not move."""
        if set(_split(value)) - GOOGLE_MCP_APPS:
            raise ValueError(f"CONNECTED_APPS_GOOGLE_MCP: only {', '.join(sorted(GOOGLE_MCP_APPS))} can run over Google's MCP servers so far")
        return value

    @field_validator("connected_apps_keys")
    @classmethod
    def _keys_are_fernet_keys(cls, value: SecretStr) -> SecretStr:
        for index, key in enumerate(_split(value.get_secret_value()), start=1):
            try:
                Fernet(key)
            except ValueError:
                # The position, never the value: this is a secret, and a half-pasted key is still most of one.
                raise ValueError(f"CONNECTED_APPS_KEYS: key {index} is not a Fernet key (32 url-safe base64-encoded bytes)") from None
        return value

    @field_validator("connected_apps_public_url")
    @classmethod
    def _public_url_is_https(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            return value
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname:
            return value
        if parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS:
            return value
        raise ValueError("CONNECTED_APPS_PUBLIC_URL must start with https:// (http:// only for localhost)")

    @property
    def enabled_app_ids(self) -> list[str]:
        return _split(self.connected_apps_enabled)

    @property
    def google_mcp_app_ids(self) -> frozenset[str]:
        return frozenset(_split(self.connected_apps_google_mcp))

    @property
    def keys(self) -> list[str]:
        """The sealing keys, newest first."""
        return _split(self.connected_apps_keys.get_secret_value())

    @property
    def redirect_uri(self) -> str:
        return f"{self.connected_apps_public_url}/v1/apps/oauth/callback" if self.connected_apps_public_url else ""

    def client_for(self, provider: Provider) -> tuple[str, SecretStr] | None:
        """The provider's OAuth client id and secret, or None while either is unset."""
        client = {
            "google": (self.google_oauth_client_id, self.google_oauth_client_secret),
            "notion": (self.notion_oauth_client_id, self.notion_oauth_client_secret),
            "slack": (self.slack_oauth_client_id, self.slack_oauth_client_secret),
            "x": (self.x_oauth_client_id, self.x_oauth_client_secret),
            "facebook": (self.facebook_app_id, self.facebook_app_secret),
        }[provider]
        return client if client[0] and client[1].get_secret_value() else None
