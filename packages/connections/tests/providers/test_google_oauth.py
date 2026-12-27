"""Connecting a Google account: what is asked for, who the account is, and what is refused rather than stored half-known."""
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from connected_apps import flows, host
from connected_apps.catalog import SecretMethod, registry
from connected_apps.catalog.gmail import MODIFY
from connected_apps.catalog.googlecalendar import EVENTS, FREEBUSY
from connected_apps.catalog.googlefiles import (
    DOCUMENTS,
    DRIVE_FILE,
    DRIVE_READONLY,
    SPREADSHEETS,
)
from connected_apps.host import Identity
from connected_apps.providers import CHECK_SECRET, IDENTIFY, oauth
from connected_apps.vault import Vault

from ..memory import GOOGLE_ACCESS, GOOGLE_REFRESH, configure
from .google import b64

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
EMAIL_SCOPES = {"openid", "https://www.googleapis.com/auth/userinfo.email"}
ID_TOKEN = ".".join([b64('{"alg":"RS256"}'), b64('{"sub":"1099","email":"ana@example.com"}'), "signature"])


def tokens(**changes) -> dict:
    return {"access_token": GOOGLE_ACCESS, "refresh_token": GOOGLE_REFRESH, "expires_in": 3599, "token_type": "Bearer", "id_token": ID_TOKEN,
            "scope": f"openid {MODIFY} https://www.googleapis.com/auth/userinfo.email"} | changes


@pytest.fixture
def google(monkeypatch):
    """The real catalog over the in-memory store, with a token endpoint that answers `google["answer"]`."""
    real, state = registry._APPS, {"answer": tokens(), "requests": []}

    def handle(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        return httpx.Response(200, json=state["answer"])

    state["memory"], _ = configure(monkeypatch, transport=httpx.MockTransport(handle), connected_apps_enabled="gmail,googlecalendar,googledrive,googlesheets,googledocs")
    monkeypatch.setattr(registry, "_APPS", real)
    return state


async def connect(app: str) -> tuple[dict, flows.Completed]:
    started = await flows.start_connect(ANA, app, "personal", f"/#/apps/{app}")
    asked = {k: v[0] for k, v in parse_qs(urlsplit(started.authorize_url).query).items()}
    return asked, await flows.complete_connect({"state": asked["state"], "code": "the-code"}, started.cookie)


@pytest.mark.parametrize(("app", "scopes"), [("gmail", {MODIFY}), ("googlecalendar", {EVENTS, FREEBUSY}),
    ("googledrive", {DRIVE_FILE, DRIVE_READONLY}), ("googlesheets", {SPREADSHEETS, DRIVE_FILE}), ("googledocs", {DOCUMENTS, DRIVE_FILE})])
async def test_the_consent_page_is_asked_for_this_apps_scopes_and_a_lasting_grant(google, app, scopes):
    asked, _ = await connect(app)

    assert set(asked["scope"].split()) == EMAIL_SCOPES | scopes
    assert asked["access_type"] == "offline" and asked["prompt"] == "consent" and asked["code_challenge_method"] == "S256"
    # With it, a Calendar connection's token could read the mailbox once Gmail was connected.
    assert "include_granted_scopes" not in asked


async def test_the_account_is_the_id_tokens_subject_and_shown_as_its_email(google):
    _, done = await connect("gmail")

    assert done.error is None and done.connection.provider_account_id == "1099" and done.connection.name == "ana@example.com"
    assert MODIFY in done.connection.granted_scopes and done.connection.in_use
    row = google["memory"].rows[done.connection.id]
    assert Vault.from_settings(host.settings()).open(row["sealed_secret"])[0] == GOOGLE_REFRESH
    assert timedelta(minutes=55) < row["access_expires_at"] - datetime.now(UTC) < timedelta(hours=1)


async def test_a_scope_the_person_unticked_is_not_counted_as_granted(google):
    google["answer"] = tokens(scope=f"openid https://www.googleapis.com/auth/userinfo.email {EVENTS}")

    _, done = await connect("googlecalendar")

    assert FREEBUSY not in done.connection.granted_scopes and EVENTS in done.connection.granted_scopes


@pytest.mark.parametrize("missing", [{"refresh_token": None}, {"id_token": None}, {"id_token": "not.a-token"}, {"id_token": f"x.{b64('[]')}.y"}])
async def test_an_answer_that_does_not_say_whose_or_would_not_last_is_never_stored(google, missing):
    google["answer"] = tokens(**missing)

    _, done = await connect("gmail")

    assert done.error == "provider_error" and google["memory"].rows == {}


async def test_revoke_posts_the_token_to_googles_revoke_endpoint():
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    assert await oauth.revoke("google", token="t-1", client_id="i", client_secret="s", transport=httpx.MockTransport(handle), timeout=5) is True
    assert str(seen[0].url) == "https://oauth2.googleapis.com/revoke" and parse_qs(seen[0].content.decode()) == {"token": ["t-1"]}


def test_every_app_in_the_catalog_can_be_connected():
    by_secret = {entry.id for entry in registry.all_apps() if isinstance(entry.method, SecretMethod)}

    assert by_secret == set(CHECK_SECRET) and {entry.id for entry in registry.all_apps()} - by_secret == set(IDENTIFY)
