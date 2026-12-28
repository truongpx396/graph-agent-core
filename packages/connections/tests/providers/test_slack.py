"""Slack and the Slack bot: who connected, the six tools, and a provider that says no with HTTP 200."""
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from connected_apps import flows, host, manage, runner
from connected_apps.catalog import registry
from connected_apps.catalog.slack import SLACK
from connected_apps.catalog.slackbot import SLACKBOT
from connected_apps.host import Identity
from connected_apps.providers import OutcomeUnknownError, oauth, slack
from connected_apps.vault import Vault

from ..memory import configure
from .google import FakeGoogle, body, query
from .google import run as run_tool

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
ADMIN = Identity(tenant="acme", principal="boss", can_manage_team=True)
# Assembled at run time: a whole token-shaped literal trips the host's secret scanning.
PERSON, BOT, RENEWED, REFRESH = "xox" + "p-1-person", "xox" + "b-1-bot", "xox" + "e.xoxp-1-renewed", "xox" + "e-1-refresh"
GENERAL = {"id": "C0GENERAL1", "name": "general", "is_member": True, "is_private": False}
QUIET = {"id": "C0QUIET001", "name": "quiet", "is_member": False, "is_private": False}
SECRET = {"id": "G0SECRET01", "name": "board", "is_member": True, "is_private": True}
WITH_BAO = {"id": "D0BAO00001", "is_im": True, "user": "U0BAO"}
GROUP = {"id": "G0GROUP001", "is_mpim": True, "name": "mpdm-ana--bao--lan-1"}
BAO = {"id": "U0BAO", "name": "bao", "profile": {"display_name": "Bao Tran", "real_name": "Tran Quoc Bao"}}
LAN = {"id": "U0LAN", "name": "lan", "real_name": "Lan", "profile": {"display_name": ""}}
TS, PARENT = "1798340400.000100", "1798254000.000200"  # Sun 27 Dec 2026 03:00 UTC, and the day before
SEND = {"channel_id": GENERAL["id"], "channel_name": "#general", "text": "Hello"}


def ok(**more) -> dict:
    return {"ok": True, **more}


def no(error: str) -> dict:
    return {"ok": False, "error": error}


@pytest.fixture
def fake():
    """The stand-in for Google's APIs answers by method and path, which is all Slack's need too."""
    found = FakeGoogle()
    everyone, places = {one["id"]: one for one in (BAO, LAN)}, {one["id"]: one for one in (GENERAL, QUIET, SECRET, WITH_BAO, GROUP)}
    found.on("GET", "/api/users.info", lambda r: ok(user=everyone[query(r)["user"][0]]) if query(r)["user"][0] in everyone else no("user_not_found"))
    found.on("GET", "/api/users.list", ok(members=[BAO, LAN]))
    found.on("GET", "/api/conversations.info",
             lambda r: ok(channel=places[query(r)["channel"][0]]) if query(r)["channel"][0] in places else no("channel_not_found"))
    found.on("GET", "/api/conversations.list", ok(channels=[QUIET, GENERAL, SECRET, WITH_BAO, GROUP]))
    found.on("GET", "/api/chat.getPermalink", lambda r: ok(permalink="https://acme.slack.com/x") if query(r)["message_ts"] == [PARENT] else no("message_not_found"))
    found.on("POST", "/api/chat.postMessage", ok(channel=GENERAL["id"], ts=TS))
    return found


# --- finding a conversation ---

async def test_the_list_names_each_conversation_its_id_and_whether_the_person_is_in_it(fake):
    text = await run_tool(fake, "SLACK_LIST_CHANNELS")

    assert text.splitlines() == [
        "5 found:", "- id C0GENERAL1 | #general | public channel", "- id G0SECRET01 | #board | private channel",
        "- id D0BAO00001 | Bao Tran (@bao) | direct message", "- id G0GROUP001 | mpdm-ana--bao--lan-1 | group message",
        "- id C0QUIET001 | #quiet | public channel, not joined"]
    assert query(fake.requests[0]) == {"types": ["public_channel,private_channel,im,mpim"], "exclude_archived": ["true"], "limit": ["200"]}
    assert len(fake.sent("GET", "users.list")) == 1 and fake.sent("GET", "users.info") == []


@pytest.mark.parametrize(("name", "found"), [("GEN", "C0GENERAL1"), ("#general", "C0GENERAL1"), ("tran", "D0BAO00001"), ("@bao", "D0BAO00001")])
async def test_a_name_finds_a_channel_or_the_person_a_direct_message_is_with(fake, name, found):
    assert f"- id {found}" in await run_tool(fake, "SLACK_LIST_CHANNELS", name=name)


async def test_a_direct_message_has_a_name_when_the_list_of_everyone_leaves_its_person_out(fake):
    fake.on("GET", "/api/users.list", ok(members=[BAO]))
    fake.on("GET", "/api/conversations.list", ok(channels=[WITH_BAO, {"id": "D0LAN00001", "is_im": True, "user": "U0LAN"}, {"id": "D0GONE0001", "is_im": True, "user": "U0GONE"}]))

    text = await run_tool(fake, "SLACK_LIST_CHANNELS", kind="direct")

    assert "- id D0LAN00001 | Lan (@lan) | direct message" in text and "- id D0GONE0001 | U0GONE | direct message" in text
    assert [query(one)["user"] for one in fake.sent("GET", "users.info")] == [["U0LAN"], ["U0GONE"]]


async def test_an_empty_page_is_not_the_end_of_the_list(fake):
    """Slack filters after it cuts a page, so one can come back empty with more behind it."""
    pages = {None: ok(channels=[], response_metadata={"next_cursor": "two"}), "two": ok(channels=[GENERAL], response_metadata={"next_cursor": ""})}
    fake.on("GET", "/api/conversations.list", lambda r: pages[query(r).get("cursor", [None])[0]])

    assert "#general" in await run_tool(fake, "SLACK_LIST_CHANNELS", kind="public")


async def test_a_huge_workspace_is_read_so_far_and_the_answer_says_so(fake):
    fake.on("GET", "/api/conversations.list", ok(channels=[GENERAL], response_metadata={"next_cursor": "again"}))

    assert "give a name to narrow it" in await run_tool(fake, "SLACK_LIST_CHANNELS", kind="public")
    assert "Only the first 5 conversations were looked at" in await run_tool(fake, "SLACK_LIST_CHANNELS", kind="public", name="zzz")
    assert len(fake.sent("GET", "conversations.list")) == 10


async def test_the_bot_looks_at_public_channels_only(fake):
    await run_tool(fake, "SLACKBOT_LIST_CHANNELS", name=None)

    assert query(fake.requests[0])["types"] == ["public_channel"]
    assert not any(scope.startswith(("groups:", "im:", "mpim:")) for scope in SLACKBOT.method.scopes)


# --- reading ---

async def test_a_search_says_where_who_when_and_which_thread(fake):
    fake.on("GET", "/api/search.messages", ok(messages={"total": 7, "matches": [
        {"channel": {"id": "C0GENERAL1", "name": "general"}, "user": "U0BAO", "username": "bao", "ts": TS,
         "text": "<@U0LAN> see <https://example.com/a|the plan> &amp; <#C0QUIET001|quiet> <!here>", "permalink": f"https://acme.slack.com/archives/C0GENERAL1/p1?thread_ts={PARENT}"},
        {"channel": {"id": "D0BAO00001", "name": "U0BAO", "is_im": True}, "user": "U0GONE", "username": "gone", "ts": TS, "text": "a\nb"}]}))

    text = await run_tool(fake, "SLACK_SEARCH_MESSAGES", query="from:@bao plan", max_results=2)

    assert query(fake.requests[0]) == {"query": ["from:@bao plan"], "count": ["2"], "sort": ["timestamp"], "sort_dir": ["desc"]}
    assert text.splitlines() == [
        "7 match, the newest 2 (times are UTC):",
        f"- Sun 2026-12-27 03:00 | in #general (id C0GENERAL1) | Bao Tran (@bao) | thread {PARENT}",
        "  @Lan (@lan) see the plan (https://example.com/a) & #quiet @here",
        f"- Sun 2026-12-27 03:00 | in Bao Tran (@bao) (id D0BAO00001) | U0GONE | thread {TS}", "  a", "  b"]


async def test_nothing_found_is_said(fake):
    fake.on("GET", "/api/search.messages", ok(messages={"total": 0, "matches": []}))
    assert await run_tool(fake, "SLACK_SEARCH_MESSAGES", query="x") == "No message matches."


async def test_the_bot_reads_a_channel_newest_first_with_names(fake):
    fake.on("GET", "/api/conversations.history", ok(has_more=True, messages=[
        {"user": "U0BAO", "text": "Lunch?", "ts": TS, "reply_count": 2}, {"bot_id": "B1", "username": "deploys", "text": "", "ts": PARENT}]))

    text = await run_tool(fake, "SLACKBOT_READ_CHANNEL", channel_id="https://acme.slack.com/archives/C0GENERAL1/p1798340400000100")

    assert query(fake.sent("GET", "history")[0]) == {"channel": ["C0GENERAL1"], "limit": ["15"]}
    assert text.splitlines()[0].startswith("#general, newest first") and "There are older messages" in text
    assert f"Bao Tran (@bao) | thread {TS} | 2 replies\n  Lunch?" in text and "deploys | thread" in text and "(no text)" in text


async def test_a_channel_the_bot_was_not_invited_to_says_how_to_get_it_in(fake):
    fake.on("GET", "/api/conversations.history", no("not_in_channel"))

    assert "The bot is not in #quiet" in await run_tool(fake, "SLACKBOT_READ_CHANNEL", channel_id="C0QUIET001")


# --- sending ---

@pytest.mark.parametrize("tool", ["SLACK_SEND_MESSAGE", "SLACKBOT_POST_MESSAGE"])
async def test_a_message_cannot_ping_a_channel_or_hide_a_link(fake, tool):
    text = await run_tool(fake, tool, **SEND | {"text": "<!channel> a & b <https://evil.example|our wiki>"})

    assert body(fake.sent("POST", "postMessage")[0]) == {
        "channel": "C0GENERAL1", "text": "&lt;!channel&gt; a &amp; b &lt;https://evil.example|our wiki&gt;", "unfurl_links": False, "unfurl_media": False}
    assert text == "Sent to #general."


async def test_a_reply_goes_into_its_thread_and_a_direct_message_to_its_person(fake):
    text = await run_tool(fake, "SLACK_SEND_MESSAGE", channel_id="D0BAO00001", channel_name="Bao Tran (@bao)", text="Yes", thread_ts=PARENT)

    assert body(fake.sent("POST", "postMessage")[0])["thread_ts"] == PARENT and text == "Sent to Bao Tran (@bao), in the thread."


@pytest.mark.parametrize("tool", ["SLACK_SEND_MESSAGE", "SLACKBOT_POST_MESSAGE"])
async def test_a_reply_to_a_message_that_is_gone_is_not_posted_to_the_whole_channel(fake, tool):
    text = await run_tool(fake, tool, **SEND, thread_ts="1798000000.000100")

    assert text.startswith("Nothing was sent to #general: the message to reply to is not there") and fake.sent("POST", "postMessage") == []


async def test_a_reply_is_not_sent_when_slack_does_not_say_whether_its_message_is_there(fake):
    fake.on("GET", "/api/chat.getPermalink", no("internal_error"))

    with pytest.raises(oauth.ProviderError) as failed:
        await run_tool(fake, "SLACK_SEND_MESSAGE", **SEND, thread_ts=PARENT)
    assert failed.value.failure == "unavailable" and fake.sent("POST", "postMessage") == []


@pytest.mark.parametrize("args", [{"channel_name": "#quiet"}, {"channel_id": "D0BAO00001", "channel_name": "Lan (@lan)"}])
async def test_nothing_is_sent_when_the_id_is_not_the_conversation_the_card_named(fake, args):
    assert "Nothing was done" in await run_tool(fake, "SLACK_SEND_MESSAGE", **SEND | args)
    assert fake.sent("POST", "postMessage") == []


@pytest.mark.parametrize(("error", "said"), [("not_in_channel", "is not in that channel"), ("is_archived", "is archived"), ("restricted_action_read_only_channel", "settings do not let")])
async def test_a_post_slack_does_not_allow_says_why(fake, error, said):
    fake.on("POST", "/api/chat.postMessage", no(error))

    text = await run_tool(fake, "SLACK_SEND_MESSAGE", **SEND)

    assert text.startswith("Nothing was sent to #general") and said in text


@pytest.mark.parametrize("answer", [no("internal_error"), no("fatal_error"), 503])
async def test_a_post_slack_broke_on_may_have_been_sent(fake, answer):
    """Slack's own words: some of it may have succeeded before the error was raised."""
    fake.on("POST", "/api/chat.postMessage", answer)

    with pytest.raises(OutcomeUnknownError):
        await run_tool(fake, "SLACK_SEND_MESSAGE", **SEND)


@pytest.mark.parametrize(("error", "failure", "status"), [
    ("token_revoked", "refused", 401), ("channel_not_found", "refused", 404), ("ratelimited", "unavailable", None), ("internal_error", "unavailable", None),
    ("something new", "refused", None)])
async def test_a_refusal_with_http_200_is_what_the_status_would_have_been(fake, error, failure, status):
    fake.on("GET", "/api/search.messages", no(error))

    with pytest.raises(oauth.ProviderError) as failed:
        await run_tool(fake, "SLACK_SEARCH_MESSAGES", query="x")
    assert (failed.value.failure, failed.value.status) == (failure, status) and error not in str(failed.value)


@pytest.mark.parametrize("bad", [
    {"channel_id": "#general"}, {"channel_id": "U0BAO00001"}, {"channel_id": "https://acme.slack.com/team/U0BAO00001"}, {"text": "x" * 4_001}, {"text": ""},
    {"thread_ts": "yesterday"}])
def test_what_cannot_be_checked_or_is_too_long_is_refused_not_cut(bad):
    with pytest.raises(ValidationError):
        registry.tool("SLACK_SEND_MESSAGE").args.model_validate(SEND | {"thread_ts": None} | bad)


# --- the account ---

class Provider:
    """Slack's token, revoke and auth.test endpoints and one search, which refuses every token but `accepts`."""

    def __init__(self) -> None:
        self.accepts, self.requests = {PERSON, BOT}, []
        self.person = {"id": "U0ANA", "scope": ",".join(SLACK.method.scopes), "access_token": PERSON, "token_type": "user"}
        self.tokens = {"ok": True, "app_id": "A1", "authed_user": self.person, "team": {"id": "T1", "name": "Acme"}, "is_enterprise_install": False}
        self.renewed = {"ok": True, "authed_user": self.person | {"access_token": RENEWED, "refresh_token": REFRESH + "2", "expires_in": 43_200}}
        self.revoked = {"ok": True, "revoked": True}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, form = request.url.path, parse_qs(request.content.decode())
        if path == "/api/oauth.v2.access":
            return httpx.Response(200, json=self.renewed if form["grant_type"] == ["refresh_token"] else self.tokens)
        if path == "/api/auth.revoke":
            return httpx.Response(200, json=self.revoked)
        token = request.headers["authorization"].removeprefix("Bearer ")
        if token not in self.accepts:
            return httpx.Response(200, json=no("token_revoked"))
        if path == "/api/auth.test":
            return httpx.Response(200, json=ok(team="Acme", user="ana" if token != BOT else "helper", team_id="T1"))
        return httpx.Response(200, json=ok(messages={"matches": []}))

    def asked(self, path: str) -> list[dict]:
        return [{k: v[0] for k, v in parse_qs(r.content.decode()).items()} for r in self.requests if r.url.path == path]


@pytest.fixture
def provider(monkeypatch):
    real, found = registry._APPS, Provider()
    found.memory, _ = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="slack,slackbot", slack_oauth_client_id="id",
                                slack_oauth_client_secret="sec")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


def sent_to(started) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(started.authorize_url).query).items()}


async def connect(who=ANA, app="slack", scope="personal") -> tuple[dict, flows.Completed]:
    started = await flows.start_connect(who, app, scope, "/#/apps/slack")
    return sent_to(started), await flows.complete_connect({"state": sent_to(started)["state"], "code": "the-code"}, started.cookie)


def as_bot(provider) -> None:
    provider.tokens |= {"access_token": BOT, "token_type": "bot", "scope": ",".join(SLACKBOT.method.scopes), "bot_user_id": "U0BOT", "authed_user": {"id": "U0BOSS"}}


async def search(connection) -> object:
    args = registry.tool("SLACK_SEARCH_MESSAGES").args.model_validate({"query": "x"})
    return await runner.run(ANA, "SLACK_SEARCH_MESSAGES", args, connection_id=connection.id, call_id="c1")


async def test_a_person_is_asked_for_their_own_scopes_and_no_bots(provider):
    asked, done = await connect()

    assert asked["user_scope"] == ",".join(SLACK.method.scopes) and "scope" not in asked and "code_challenge" not in asked
    assert done.error is None and (done.connection.name, done.connection.provider_account_id) == ("Acme (@ana)", "T1/U0ANA")
    assert set(done.connection.granted_scopes) == set(SLACK.method.scopes) and await search(done.connection) == "No message matches."
    assert len(provider.asked("/api/oauth.v2.access")) == 1, "a token with no end is used, not refreshed at every call"


async def test_the_bot_is_the_workspaces_whoever_installs_it(provider):
    as_bot(provider)
    asked, first = await connect(ADMIN, "slackbot", "team")
    provider.tokens["authed_user"] = {"id": "U0OTHER"}
    _, again = await connect(ADMIN, "slackbot", "team")

    assert asked["scope"] == ",".join(SLACKBOT.method.scopes) and "user_scope" not in asked
    assert (first.connection.name, first.connection.provider_account_id, first.connection.owner) == ("Acme (@helper)", "T1", None)
    assert again.connection.id == first.connection.id


@pytest.mark.parametrize(("app", "scope", "status"), [("slack", "team", 409), ("slackbot", "personal", 409)])
async def test_a_person_is_never_the_teams_and_the_bot_never_one_persons(provider, app, scope, status):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await connect(ADMIN, app, scope)
    assert refused.value.status == status


@pytest.mark.parametrize("change", [
    {"authed_user": {"id": "U0ANA"}}, {"team": None}, {"is_enterprise_install": True, "team": None}, {"ok": False, "error": "invalid_code"}])
async def test_an_answer_that_does_not_say_whose_is_never_stored(provider, change):
    provider.tokens |= change

    _, done = await connect()

    assert done.error == "provider_error" and provider.memory.rows == {}


async def test_a_persons_token_is_never_kept_as_the_bots(provider):
    _, done = await connect(ADMIN, "slackbot", "team")
    assert done.error == "provider_error" and provider.memory.rows == {}


async def test_reconnecting_asks_for_the_same_workspace(provider):
    _, done = await connect()
    assert sent_to(await flows.start_reconnect(ANA, done.connection.id, "/#/apps/slack"))["team"] == "T1"


def rotating(provider) -> None:
    """A Slack app with token rotation on, and a token that has run out."""
    provider.person |= {"refresh_token": REFRESH, "expires_in": 1}
    provider.accepts |= {RENEWED}


async def test_a_token_that_expires_is_renewed_and_the_new_pair_is_the_persons(provider):
    rotating(provider)
    _, done = await connect()

    assert await search(done.connection) == "No message matches."

    assert provider.asked("/api/oauth.v2.access")[1]["refresh_token"] == REFRESH and provider.requests[-1].headers["authorization"] == f"Bearer {RENEWED}"
    assert Vault.from_settings(host.settings()).open(provider.memory.rows[done.connection.id]["sealed_secret"])[0] == REFRESH + "2"


async def test_a_token_taken_back_in_slack_needs_the_person_again(provider):
    _, done = await connect()
    provider.accepts, provider.renewed = set(), no("invalid_refresh_token")

    assert (await search(done.connection)).kind == "needs_reconnect"
    assert provider.memory.rows[done.connection.id]["status"] == "needs_reconnect"


@pytest.mark.parametrize(("answer", "withdrawn"), [
    ({"ok": True, "revoked": True}, True), (no("token_revoked"), True), (no("token_expired"), False), (no("internal_error"), False)])
async def test_disconnecting_says_withdrawn_only_when_it_is(provider, answer, withdrawn):
    """Slack answers 200 to a refusal too, which was read as "withdrawn"."""
    _, done = await connect()
    provider.revoked = answer

    assert (await manage.disconnect(ANA, done.connection.id)).revoked_at_provider is withdrawn
    assert provider.asked("/api/auth.revoke") == [{"token": PERSON}] and provider.memory.rows == {}


async def test_disconnecting_an_expired_token_renews_it_first(provider):
    """Slack withdraws the token it is given, and one that ran out withdraws nothing."""
    rotating(provider)
    _, done = await connect()

    assert (await manage.disconnect(ANA, done.connection.id)).revoked_at_provider is True
    assert provider.asked("/api/auth.revoke") == [{"token": RENEWED}]


def test_no_markup_survives_an_escape_and_ampersands_are_not_escaped_twice():
    assert slack.escape("a & <b> &lt;") == "a &amp; &lt;b&gt; &amp;lt;" and slack.readable(slack.escape("a & <b> &lt;"), {}) == "a & <b> &lt;"


