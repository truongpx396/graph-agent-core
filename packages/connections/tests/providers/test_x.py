"""X: how long a post is, the four tools, what its refusals mean, and an access token that lasts two hours."""
import base64
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from connected_apps import flows, host, manage, runner
from connected_apps.catalog import registry
from connected_apps.catalog.x import X, counted
from connected_apps.host import Identity
from connected_apps.providers import OutcomeUnknownError, oauth
from connected_apps.vault import Vault

from ..memory import configure
from .google import KEY, FakeGoogle, body, query
from .google import run as run_tool

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
BOSS = Identity(tenant="acme", principal="boss", can_manage_team=True)
ME = {"data": {"id": "77", "name": "Ana", "username": "ana"}}
USERS = {"users": [{"id": "42", "username": "bao", "name": "Bao"}, {"id": "77", "username": "ana", "name": "Ana"}]}
THEIRS = "1900000000000000001"
ASKED = {"id": THEIRS, "author_id": "42", "created_at": "2026-12-26T09:00:00.000Z", "text": "@ana does it ship\nsoon?",
         "public_metrics": {"like_count": 3, "reply_count": 0, "repost_count": 1}}
REPLY = {"post_id": THEIRS, "author": "@bao", "text": "Yes, on Monday"}
PROBLEMS = "https://api.x.com/2/problems/"


def problem(status: int, kind: str, detail: str = "secret provider words") -> httpx.Response:
    return httpx.Response(status, json={"type": PROBLEMS + kind, "title": "x", "status": status, "detail": detail})


@pytest.fixture
def fake():
    found = FakeGoogle()
    found.on("GET", "/2/users/me", ME)
    found.on("GET", "/2/users/77/mentions", {"data": [ASKED], "includes": USERS})
    found.on("GET", f"/2/tweets/{THEIRS}", {"data": ASKED, "includes": USERS})
    found.on("POST", "/2/tweets", httpx.Response(201, json={"data": {"id": "1900000000000000009", "text": "Hello"}}))
    return found


# --- how long a post is ---

@pytest.mark.parametrize(("text", "length"), [
    ("Hello", 5), ("caf\u00e9", 4), ("cafe\u0301", 4), ("Ti\u1ebfng Vi\u1ec7t", 12), ("\u65e5\u672c", 4), ("\u2018quoted\u2019", 8), ("wait\u2026", 6),
    ("see https://example.com/" + "a" * 300, 27), ("see https://example.com.", 28), ("\U0001f44d", 2), ("\U0001f44d\U0001f3fd", 2),
    ("\U0001f468\u200d\U0001f469\u200d\U0001f467", 2), ("\U0001f1fb\U0001f1f3", 2), ("\u2764\ufe0f", 2)])
def test_a_post_is_as_long_as_x_says_it_is(text, length):
    assert counted(text) == length


@pytest.mark.parametrize("text", ["a" * 281, "\u1ebf" * 141, "\U0001f44d" * 141])
def test_a_post_that_is_too_long_is_refused_not_cut(text):
    with pytest.raises(ValidationError, match=r"takes 280 at most"):
        registry.tool("X_CREATE_POST").args.model_validate({"text": text})


async def test_a_post_of_exactly_280_with_a_long_link_goes_out_whole(fake):
    text = "a" * 256 + " https://example.com/" + "b" * 100
    await run_tool(fake, "X_CREATE_POST", text=text)
    assert body(fake.requests[-1]) == {"text": text}


# --- reading ---

async def test_the_persons_posts_are_listed_with_how_they_did(fake):
    long = {"id": "5", "author_id": "77", "created_at": "2026-12-27T10:00:00.000Z", "text": "cut...", "note_post": {"text": "the whole of it"}}
    fake.on("GET", "/2/users/77/tweets", {"data": [long], "includes": USERS})

    text = await run_tool(fake, "X_GET_MY_POSTS", max_results=None)

    assert text == "Posts by @ana, newest first (times are UTC):\n- id 5 | 2026-12-27 10:00 | @ana\n  the whole of it"
    asked = query(fake.requests[-1])
    assert (asked["max_results"], asked["exclude"]) == (["10"], ["retweets"]) and "note_post" in asked["post.fields"][0]


async def test_a_mention_says_who_and_which_post_to_reply_to(fake):
    text = await run_tool(fake, "X_GET_MENTIONS", max_results=5)

    assert text.splitlines()[1:] == [f"- id {THEIRS} | 2026-12-26 09:00 | @bao | 3 likes, 1 reposts", "  @ana does it ship", "  soon?"]
    assert query(fake.requests[-1])["max_results"] == ["5"] and "exclude" not in query(fake.requests[-1])


async def test_nothing_to_list_is_said(fake):
    fake.on("GET", "/2/users/77/mentions", {"meta": {"result_count": 0}})
    assert await run_tool(fake, "X_GET_MENTIONS") == "Nobody has mentioned this account lately."


async def test_with_no_credit_left_the_person_hears_whose_job_it_is(fake):
    fake.on("GET", "/2/users/me", problem(402, "credits"))
    assert "Its operator can add some" in await run_tool(fake, "X_GET_MY_POSTS")


# --- posting ---

async def test_a_post_carries_the_calls_key_and_gives_its_link(fake):
    assert await run_tool(fake, "X_CREATE_POST", text="Hello") == "Posted: https://x.com/i/status/1900000000000000009"
    assert fake.requests[-1].headers["idempotency-key"] == str(KEY) and body(fake.requests[-1]) == {"text": "Hello"}


@pytest.mark.parametrize("post", [THEIRS, f"https://x.com/bao/status/{THEIRS}", f"https://twitter.com/i/web/status/{THEIRS}?s=20", int(THEIRS)])
@pytest.mark.parametrize("author", ["@bao", "Bao"])
async def test_a_reply_goes_under_the_post_that_was_named(fake, post, author):
    assert await run_tool(fake, "X_REPLY_TO_POST", **REPLY | {"post_id": post, "author": author}) == "Replied to @bao: https://x.com/i/status/1900000000000000009"
    assert body(fake.requests[-1]) == {"text": "Yes, on Monday", "reply": {"in_reply_to_tweet_id": THEIRS}}


async def test_nothing_is_posted_under_somebody_elses_post(fake):
    assert "is '@bao', not '@lan'" in await run_tool(fake, "X_REPLY_TO_POST", **REPLY | {"author": "@lan"})
    assert fake.sent("POST", "/tweets") == []


async def test_nothing_is_posted_under_a_post_that_is_gone(fake):
    """X answers 200 to that, with only `errors`."""
    fake.on("GET", f"/2/tweets/{THEIRS}", {"errors": [{"type": PROBLEMS + "resource-not-found"}]})
    assert "there is no post with that id" in await run_tool(fake, "X_REPLY_TO_POST", **REPLY)
    assert fake.sent("POST", "/tweets") == []


@pytest.mark.parametrize(("tool", "args", "answer", "said"), [
    ("X_REPLY_TO_POST", REPLY, problem(403, "not-authorized-for-resource"), "only to a post whose author mentioned this account"),
    ("X_CREATE_POST", {"text": "Hello"}, problem(403, "about:blank", "You are not allowed to create a Tweet with duplicate content."), "already posted the same text"),
    ("X_CREATE_POST", {"text": "Hello"}, problem(403, "client-forbidden"), "did not let this app"),
    ("X_CREATE_POST", {"text": "Hello"}, httpx.Response(403, text="<html>"), "did not let this app"),
    ("X_CREATE_POST", {"text": "Hello"}, problem(402, "credits"), "no credit left")])
async def test_a_refused_post_says_why_in_our_words(fake, tool, args, answer, said):
    fake.on("POST", "/2/tweets", answer)

    text = await run_tool(fake, tool, **args)

    assert text.startswith("Nothing was posted: ") and said in text and "secret provider words" not in text


@pytest.mark.parametrize("answer", [500, 409, httpx.ReadTimeout("lost"), {"data": {}}])
async def test_a_post_whose_answer_was_lost_may_be_out(fake, answer):
    fake.on("POST", "/2/tweets", answer)
    with pytest.raises((OutcomeUnknownError, httpx.ReadTimeout)):
        await run_tool(fake, "X_CREATE_POST", text="Hello")


async def test_too_many_calls_is_for_later(fake):
    fake.on("POST", "/2/tweets", 429)
    with pytest.raises(oauth.ProviderError) as failed:
        await run_tool(fake, "X_CREATE_POST", text="Hello")
    assert failed.value.failure == "unavailable"


@pytest.mark.parametrize("post", ["soon", "https://example.com/bao/status/1", f"https://x.com.evil.com/bao/status/{THEIRS}", "../users/me", "1" * 20])
def test_only_a_posts_id_or_its_link_becomes_part_of_the_address(post):
    with pytest.raises(ValidationError):
        registry.tool("X_REPLY_TO_POST").args.model_validate(REPLY | {"post_id": post})


# --- the account ---

class Provider:
    """X's token and revoke endpoints, and its API, which takes only the newest access token."""

    def __init__(self) -> None:
        self.given, self.requests, self.withdrawn, self.lasts = 0, [], False, 7_200
        self.scope = " ".join(X.method.scopes)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.startswith("/2/oauth2/"):
            assert request.headers["authorization"] == "Basic " + base64.b64encode(b"id:sec").decode()
        if path == "/2/oauth2/token":
            if self.withdrawn:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.given += 1
            tokens = {"token_type": "bearer", "expires_in": self.lasts, "access_token": f"access-{self.given}", "scope": self.scope}
            return httpx.Response(200, json=tokens | ({"refresh_token": f"refresh-{self.given}"} if "offline.access" in self.scope else {}))
        if path == "/2/oauth2/revoke":
            return httpx.Response(200, json={"revoked": True})
        if request.headers["authorization"] != f"Bearer access-{self.given}":
            return httpx.Response(401, json={"title": "Unauthorized"})
        return httpx.Response(200, json=ME if path == "/2/users/me" else {"meta": {"result_count": 0}})

    def asked(self, path: str) -> list[dict]:
        return [{k: v[0] for k, v in parse_qs(r.content.decode()).items()} for r in self.requests if r.url.path == path]


@pytest.fixture
def provider(monkeypatch):
    real, found = registry._APPS, Provider()
    found.memory, _ = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="x", x_oauth_client_id="id", x_oauth_client_secret="sec")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


async def connect(who=ANA, scope="personal") -> tuple[dict, flows.Completed]:
    started = await flows.start_connect(who, "x", scope, "/#/apps/x")
    asked = {k: v[0] for k, v in parse_qs(urlsplit(started.authorize_url).query).items()}
    return asked, await flows.complete_connect({"state": asked["state"], "code": "the-code"}, started.cookie)


async def posts(connection) -> object:
    return await runner.run(ANA, "X_GET_MY_POSTS", registry.tool("X_GET_MY_POSTS").args.model_validate({}), connection_id=connection.id, call_id="c1")


async def test_a_person_connects_under_their_handle_with_a_proof_for_the_code(provider):
    asked, done = await connect()

    assert set(asked["scope"].split()) == {"tweet.read", "tweet.write", "users.read", "offline.access"} and asked["code_challenge_method"] == "S256"
    assert len(provider.asked("/2/oauth2/token")[0]["code_verifier"]) >= 43
    assert done.error is None and (done.connection.name, done.connection.provider_account_id) == ("@ana", "77")
    assert await posts(done.connection) == "No posts yet." and provider.given == 1, "a token good for two hours is used, not renewed at every call"


async def test_after_two_hours_the_token_is_renewed_and_the_new_pair_kept(provider):
    provider.lasts = 1
    _, done = await connect()
    provider.lasts = 7_200

    assert await posts(done.connection) == "No posts yet."

    assert provider.asked("/2/oauth2/token")[1]["refresh_token"] == "refresh-1"
    assert Vault.from_settings(host.settings()).open(provider.memory.rows[done.connection.id]["sealed_secret"])[0] == "refresh-2"


async def test_access_taken_back_on_x_needs_the_person_again(provider):
    _, done = await connect()
    provider.given, provider.withdrawn = 9, True

    assert (await posts(done.connection)).kind == "needs_reconnect"


async def test_an_account_that_would_stop_in_two_hours_is_not_kept(provider):
    provider.scope = "tweet.read users.read tweet.write"

    _, done = await connect()

    assert done.error == "provider_error" and provider.memory.rows == {}


async def test_disconnecting_withdraws_the_access_on_x(provider):
    _, done = await connect()

    assert (await manage.disconnect(ANA, done.connection.id)).revoked_at_provider is True
    assert provider.asked("/2/oauth2/revoke")[0]["token"] == "refresh-1" and provider.memory.rows == {}


async def test_nobody_connects_their_own_account_for_the_team(provider):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await connect(BOSS, "team")
    assert refused.value.status == 409
