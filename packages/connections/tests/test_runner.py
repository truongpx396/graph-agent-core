"""A tool call through a connected account: the credential (fresh, refreshed once, or needing reconnect), the provider, scrub then bound."""
import asyncio
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import BaseModel

from connected_apps import host, runner, tokens
from connected_apps.catalog import registry
from connected_apps.host import Identity
from connected_apps.providers import oauth
from connected_apps.refusals import Refused
from connected_apps.vault import Vault

from .memory import (
    BOT,
    GOOGLE_ACCESS,
    GOOGLE_REFRESH,
    MAIL,
    TELEGRAM_TOKEN,
    Search,
    Send,
    configure,
    connect,
    settings,
)

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
NEW_ACCESS = "ya29" + ".a0NEWfakeaccesstoken0123456789abcd"
ROTATED = "1/" + "/0gROTATEDfakerefreshtoken0123456789"


class Google:
    """The token endpoint: counts refreshes and answers what the test set."""

    def __init__(self, status: int = 200, body: dict | None = None, delay: float = 0.0):
        self.status, self.body, self.delay, self.refreshes = status, body or {"access_token": NEW_ACCESS, "expires_in": 3600}, delay, []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.refreshes.append(parse_qs(request.content.decode())["refresh_token"][0])
        await asyncio.sleep(self.delay)
        return httpx.Response(self.status, json=self.body)


class Provider:
    """A tool's runner: records the credential it was handed and answers `text`."""

    def __init__(self, text: str = "3 messages", error: Exception | None = None):
        self.text, self.error, self.credentials, self.keys = text, error, [], []

    async def __call__(self, credential: str, args: BaseModel, transport, timeout: float, key) -> str:
        self.credentials.append(credential)
        self.keys.append(key)
        if self.error:
            raise self.error
        return self.text


@pytest.fixture
def google():
    return Google()


@pytest.fixture
def memory(monkeypatch, google):
    return configure(monkeypatch, transport=httpx.MockTransport(google))[0]


@pytest.fixture
def provider(monkeypatch):
    found = Provider()
    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEARCH", found)
    return found


def reconfigure(**overrides) -> None:
    """Same keys and stores, one setting changed (a model_copy would skip validation and leave a key unwrapped)."""
    keys = host.settings().connected_apps_keys.get_secret_value()
    host.configure(source=host._current().source, flows=host.flows(), settings=settings(**({"connected_apps_keys": keys} | overrides)),
                   transport=host.transport())


async def search(connection, query: str = "invoice", call_id: str = "call-1"):
    return await runner.run(ANA, "MAIL_SEARCH", Search(query=query), connection_id=connection.id, call_id=call_id)


async def send(connection, call_id: str = "call-1"):
    return await runner.run(ANA, "MAIL_SEND", Send(to="bo@example.com", subject="Hi"), connection_id=connection.id, call_id=call_id)


async def test_a_fresh_access_token_is_used_without_a_refresh(memory, google, provider):
    connection = await connect(memory)

    assert await search(connection) == "3 messages"
    assert provider.credentials == [GOOGLE_ACCESS] and google.refreshes == []
    assert memory.rows[connection.id]["last_used_at"] is not None


async def test_a_token_about_to_expire_is_refreshed_first_and_the_new_one_is_stored(memory, google, provider):
    connection = await connect(memory, expires_in=timedelta(seconds=30))

    await search(connection)

    assert google.refreshes == [GOOGLE_REFRESH] and provider.credentials == [NEW_ACCESS]
    assert Vault.from_settings(host.settings()).open(memory.rows[connection.id]["sealed_access_token"])[0] == NEW_ACCESS
    assert memory.locks == [connection.id]  # the cross-process lock was taken for the refresh


async def test_a_rotated_refresh_token_replaces_the_old_one(memory, google, provider):
    google.body = {"access_token": NEW_ACCESS, "expires_in": 3600, "refresh_token": ROTATED}
    connection = await connect(memory, access=None, expires_in=None)

    await search(connection)

    assert Vault.from_settings(host.settings()).open(memory.rows[connection.id]["sealed_secret"])[0] == ROTATED


async def test_two_calls_that_both_find_the_token_expired_make_one_refresh(memory, google, provider):
    google.delay = 0.05
    connection = await connect(memory, expires_in=timedelta(seconds=-5))

    await asyncio.gather(search(connection), search(connection))

    assert google.refreshes == [GOOGLE_REFRESH] and provider.credentials == [NEW_ACCESS, NEW_ACCESS]


async def test_a_refused_refresh_marks_the_account_and_records_why_and_calls_nothing(memory, google, provider):
    google.status, google.body = 400, {"error": "invalid_grant"}
    connection = await connect(memory, expires_in=timedelta(seconds=-5))

    result = await search(connection)

    assert isinstance(result, Refused) and result.kind == "needs_reconnect"
    assert memory.rows[connection.id]["status"] == "needs_reconnect" and provider.credentials == []
    assert [e["kind"] for e in memory.events] == ["refresh_refused"] and memory.events[0]["actor"] == "system"


async def test_an_unanswered_refresh_is_unavailable_and_changes_nothing(memory, google, provider):
    google.status = 503
    connection = await connect(memory, expires_in=timedelta(seconds=-5))

    result = await search(connection)

    assert result.kind == "provider_unavailable" and memory.rows[connection.id]["status"] == "active" and memory.events == []


async def test_a_secret_no_key_opens_needs_reconnect(memory, provider):
    connection = await connect(memory, expires_in=timedelta(seconds=-5))
    reconfigure(connected_apps_keys=Fernet.generate_key().decode())

    result = await search(connection)

    assert result.kind == "needs_reconnect" and memory.rows[connection.id]["status"] == "needs_reconnect"


async def test_a_pasted_secret_is_the_credential(memory, monkeypatch):
    connection = await connect(memory, app="bot", secret=TELEGRAM_TOKEN, access=None, expires_in=None, granted=())

    assert await tokens.credential("acme", connection, BOT) == TELEGRAM_TOKEN


async def test_the_result_is_scrubbed_before_it_is_cut(memory, provider):
    # A token straddling the cut: cut first, its head would survive as a fragment the scrubber no longer recognizes.
    provider.text = "x" * 990 + NEW_ACCESS + " tail"
    connection = await connect(memory)
    reconfigure(connected_apps_result_max_chars=1000)

    result = await search(connection)

    assert "ya29" not in result and "a0NEW" not in result and result.startswith("x" * 990) and "[cut:" in result


async def test_a_short_result_is_not_marked_cut(memory, provider):
    assert "[cut:" not in await search(await connect(memory))


@pytest.mark.parametrize(("failure", "kind"), [("refused", "provider_refused"), ("unavailable", "provider_unavailable")])
async def test_a_providers_failure_is_a_refusal_with_no_body(memory, provider, failure, kind):
    provider.error = oauth.ProviderError("google", failure, 403)
    connection = await connect(memory)

    result = await search(connection)

    assert result.kind == kind and "403" not in result.message and result.app_name == "Mail"


@pytest.mark.parametrize("lost", [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("closed")])
async def test_a_write_whose_answer_was_lost_is_a_timeout_never_nothing_was_done(memory, monkeypatch, lost):
    """A `TimeoutError`, whatever broke: the host tells the agent to check first for that type only, and any other reads as "failed, try again"."""
    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEND", Provider(error=lost))

    with pytest.raises(TimeoutError) as raised:
        await send(await connect(memory))
    assert "Mail did not confirm" in str(raised.value)


async def test_a_read_whose_answer_was_lost_is_unavailable(memory, provider):
    provider.error = httpx.ReadTimeout("slow")

    assert (await search(await connect(memory))).kind == "provider_unavailable"


async def test_a_fresh_token_the_provider_refuses_marks_the_account(memory, provider):
    """The person took the access back at the provider: the token has not expired, so no refresh would find out."""
    provider.error = oauth.ProviderError("google", "refused", 401)
    connection = await connect(memory)

    assert (await search(connection)).kind == "needs_reconnect"
    assert memory.rows[connection.id]["status"] == "needs_reconnect" and memory.events[0]["detail"] == "HTTP 401"


async def test_an_id_the_provider_does_not_know_says_so(memory, provider):
    provider.error = oauth.ProviderError("google", "refused", 404)

    result = await search(await connect(memory))

    assert result.kind == "provider_refused" and "nothing with that id" in result.message


async def test_the_key_is_the_calls_own_and_the_same_each_time_it_is_delivered(memory, provider):
    connection = await connect(memory)

    for call_id in ("call-1", "call-1", "call-2"):
        await search(connection, call_id=call_id)

    first, again, other = provider.keys
    assert first == again != other
    # The same call id under another tenant or another account is another call.
    assert len({runner.call_key("acme", "a", "call-1"), runner.call_key("acme", "b", "call-1"), runner.call_key("other", "a", "call-1")}) == 3


async def test_a_connection_not_granted_what_the_tool_needs_is_missing_scope(memory, monkeypatch):
    sender = Provider()
    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEND", sender)
    connection = await connect(memory, granted=("mail.read",))

    result = await send(connection)

    assert result.kind == "missing_scope" and sender.credentials == []


async def test_an_account_other_than_the_one_approved_is_account_changed(memory, provider):
    approved = await connect(memory, account="old@example.com", in_use=False)
    await connect(memory, account="new@example.com")

    result = await search(approved)

    assert result.kind == "account_changed" and provider.credentials == []


async def test_the_teams_account_a_teammate_approved_runs_although_they_have_their_own(memory, provider):
    """The card named the team's account. Choosing again for the person who approved it found their own, and refused every such approval."""
    team = await connect(memory, scope="team", account="team@example.com")
    await connect(memory, account="ana@example.com")

    assert await search(team) == "3 messages" and len(provider.credentials) == 1


async def test_a_team_account_replaced_since_it_was_approved_is_account_changed(memory, provider):
    old = await connect(memory, scope="team", account="old-team@example.com", in_use=False)
    await connect(memory, scope="team", account="team@example.com")

    result = await search(old)

    assert result.kind == "account_changed" and provider.credentials == []


async def test_somebody_elses_personal_account_never_runs_for_me(memory, provider):
    """The last line of defence behind the owner-only approval: Bo's connection id in Ana's hands reaches nothing."""
    bos = await connect(memory, owner="bo", account="bo@example.com")
    await connect(memory, account="ana@example.com")

    assert (await search(bos)).kind == "account_changed" and provider.credentials == []


async def test_a_system_run_never_acts_through_a_personal_account_it_was_handed(memory, provider):
    mine = await connect(memory)
    system = Identity(tenant="acme", principal="ana", can_manage_team=False, system_run=True)

    result = await runner.run(system, "MAIL_SEARCH", Search(query="x"), connection_id=mine.id, call_id="call-1")

    assert result.kind == "not_connected" and provider.credentials == []


async def test_a_tool_whose_provider_is_not_built_yet_is_unavailable(memory):
    result = await search(await connect(memory))

    assert result.kind == "provider_unavailable"


async def test_account_for_an_app_not_in_the_catalog_is_not_connected(memory):
    result = await runner.account_for(ANA, "nope")

    assert isinstance(result, Refused) and result.kind == "not_connected"


def test_a_tool_id_not_in_the_catalog_is_the_hosts_bug(memory):
    with pytest.raises(LookupError):
        runner.lookup("NOPE_TOOL")


@pytest.mark.parametrize(("setting", "tool", "text"), [("gmail", "MAIL_SEARCH", "over mcp"), ("", "MAIL_SEARCH", "over rest"), ("gmail", "MAIL_SEND", "over rest")])
async def test_an_app_listed_for_googles_mcp_server_uses_it_for_the_tools_that_have_moved(memory, monkeypatch, setting, tool, text):
    monkeypatch.setattr(runner.registry, "_APPS", (replace(MAIL, id="gmail"),))
    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEARCH", Provider("over rest"))
    monkeypatch.setitem(runner.TOOL_RUNNERS, "MAIL_SEND", Provider("over rest"))
    monkeypatch.setitem(runner.MCP_RUNNERS, "gmail", {"MAIL_SEARCH": Provider("over mcp")})
    reconfigure(connected_apps_google_mcp=setting)
    connection = await connect(memory, app="gmail")

    assert await (search(connection) if tool == "MAIL_SEARCH" else send(connection)) == text


# --- a tool that reads from a second app ---

class Both:
    """Facebook and Drive behind one transport, and the token each was given."""

    def __init__(self) -> None:
        self.drive_status, self.page_status, self.seen = 200, 200, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append((request.url.host, request.method, request.headers["authorization"]))
        if request.url.host == "www.googleapis.com":
            media = "alt=media" in str(request.url)
            return httpx.Response(self.drive_status, **({"content": b"x"} if media else {"json": {"id": "d1", "name": "a.png", "mimeType": "image/png", "size": "1"}}))
        if self.page_status != 200:
            return httpx.Response(self.page_status, json={"error": {"code": 190}})
        return httpx.Response(200, json={"id": "10_6"})


@pytest.fixture
def both(monkeypatch):
    real, found = registry._APPS, Both()
    found.memory, _ = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="facebook,googledrive", facebook_app_id="id", facebook_app_secret="sec")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


async def page(both, **more):
    return await connect(both.memory, app="facebook", account="77/10", secret="page-token", access="page-token", expires_in=None, granted=registry.app("facebook").method.scopes, **more)


async def drive(both, **more):
    return await connect(both.memory, app="googledrive", **({"granted": registry.app("googledrive").method.scopes} | more))


async def post_picture(connection):
    args = registry.tool("FB_PUBLISH_PAGE_PHOTOS").args.model_validate({"message": "Hello", "pictures": [{"file_id": "d1", "name": "a.png"}]})
    return await runner.run(ANA, "FB_PUBLISH_PAGE_PHOTOS", args, connection_id=connection.id, call_id="c1")


async def test_a_picture_goes_from_the_persons_drive_to_their_page_each_with_its_own_token(both):
    source, target = await drive(both), await page(both)

    assert await post_picture(target) == "Posted with 1 picture: https://www.facebook.com/10_6"
    assert {(host, token) for host, _, token in both.seen} == {("www.googleapis.com", f"Bearer {GOOGLE_ACCESS}"), ("graph.facebook.com", "Bearer page-token")}
    assert all(both.memory.rows[one.id]["last_used_at"] for one in (source, target))


@pytest.mark.parametrize(("connected", "kind"), [(None, "not_connected"), ({"granted": ("openid",)}, "missing_scope"), ({"owner": "bao"}, "not_connected")])
async def test_without_a_drive_it_may_read_nothing_is_sent_and_the_refusal_names_drive(both, connected, kind):
    """The kind and the app are what the connect card is made of: naming the Page would send the person to reconnect the wrong account."""
    if connected:
        await drive(both, **connected)
    found = await post_picture(await page(both))

    assert (found.kind, found.app) == (kind, "googledrive") and both.seen == []


@pytest.mark.parametrize(("status", "kind"), [(401, "needs_reconnect"), (403, "provider_refused"), (500, "provider_unavailable")])
async def test_a_drive_that_refuses_is_not_taken_for_the_page(both, status, kind):
    source, target = await drive(both), await page(both)
    both.drive_status = status

    found = await post_picture(target)

    assert (found.kind, found.app) == (kind, "googledrive") and all(host == "www.googleapis.com" for host, _, _ in both.seen)
    assert both.memory.rows[target.id]["status"] == "active" and (both.memory.rows[source.id]["status"] == "needs_reconnect") is (status == 401)


async def test_a_page_that_refuses_is_not_taken_for_the_drive(both):
    source, target = await drive(both), await page(both)
    both.page_status = 400

    found = await post_picture(target)

    assert (found.kind, found.app) == ("needs_reconnect", "facebook") and both.memory.rows[source.id]["status"] == "active"


def test_a_tool_that_reads_from_an_app_not_offered_here_is_not_offered(both):
    page_app = registry.app("facebook")
    alone = settings(connected_apps_enabled="facebook", facebook_app_id="id", facebook_app_secret="sec")

    assert "FB_PUBLISH_PAGE_PHOTOS" in {tool.tool_id for tool in registry.offered_tools(page_app, host.settings())}
    assert {tool.tool_id for tool in registry.offered_tools(page_app, alone)} == {"FB_LIST_PAGE_POSTS", "FB_PUBLISH_PAGE_POST", "FB_REPLY_TO_COMMENT"}
