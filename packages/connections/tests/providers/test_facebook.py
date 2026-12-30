"""A Facebook Page: which Page a sign-in connects, the tools, what Facebook's error codes mean, and what a disconnect ends."""
import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from connected_apps import flows, host, manage, runner
from connected_apps.catalog import registry
from connected_apps.catalog.facebook import FACEBOOK
from connected_apps.host import Identity
from connected_apps.providers import (
    CARRYING_RUNNERS,
    OutcomeUnknownError,
    SourceError,
    facebook_media,
    oauth,
)
from connected_apps.vault import Vault

from ..memory import configure
from .google import KEY, FakeGoogle, body, query
from .google import run as run_tool

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
BAO = Identity(tenant="acme", principal="bao", can_manage_team=False)
BOSS = Identity(tenant="acme", principal="boss", can_manage_team=True)
V = "/v27.0"
SHOP = {"id": "10", "name": "Acme Shop", "access_token": "page-shop"}
CAFE = {"id": "11", "name": "Acme Cafe", "access_token": "page-cafe"}
ASKED = {"id": "10_5_7", "message": "Are you open\non Sunday?", "created_time": "2026-12-27T09:00:00+0000", "from": {"name": "Lan", "id": "99"}}
ANSWER = {"comment_id": "10_5_7", "comment": "Are you open on Sunday?", "message": "Yes, from 9."}


def no(code: int, status: int = 400, **more) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": "secret provider words", "type": "OAuthException", "code": code, **more}})


@pytest.fixture
def fake():
    found = FakeGoogle()
    found.on("GET", f"{V}/10_5_7", ASKED)
    found.on("POST", f"{V}/10_5_7/comments", {"id": "10_5_8"})
    found.on("POST", f"{V}/me/feed", {"id": "10_6"})
    return found


# --- the tools ---

async def test_posts_are_listed_with_their_newest_comments_and_the_ids_to_answer(fake):
    fake.on("GET", f"{V}/me/feed", {"data": [
        {"id": "10_5", "message": "New hours", "created_time": "2026-12-26T08:00:00+0000", "is_published": True, "comments": {"data": [ASKED, {"id": "10_5_6", "message": "Nice"}]}},
        {"id": "10_4", "created_time": "2026-12-25T08:00:00+0000", "is_published": False}]})

    text = await run_tool(fake, "FB_LIST_PAGE_POSTS")

    assert text.splitlines()[1:] == [
        "- 2026-12-26 08:00 | https://www.facebook.com/10_5", "  New hours",
        "  - comment id 10_5_7 | 2026-12-27 09:00 | Lan: Are you open on Sunday?", "  - comment id 10_5_6 |  | someone: Nice",
        "- 2026-12-25 08:00 (not published) | https://www.facebook.com/10_4", "  (no text)"]
    assert query(fake.requests[0])["limit"] == ["10"]


async def test_a_page_with_no_posts_says_so(fake):
    fake.on("GET", f"{V}/me/feed", {"data": []})
    assert await run_tool(fake, "FB_LIST_PAGE_POSTS") == "No posts yet."


@pytest.mark.parametrize(("link", "sent"), [(None, {"message": "Hello"}), ("https://example.com/a?b=1", {"message": "Hello", "link": "https://example.com/a?b=1"})])
async def test_a_post_goes_out_as_the_page_and_gives_its_link(fake, link, sent):
    assert await run_tool(fake, "FB_PUBLISH_PAGE_POST", message="Hello", link=link) == "Posted: https://www.facebook.com/10_6"
    assert body(fake.requests[0]) == sent


@pytest.mark.parametrize("link", ["http://example.com", "javascript:alert(1)", "https://bank.example.com@evil.example.com/", "https://example.com/a b", "https:///x", "example.com"])
def test_a_link_is_one_plain_https_address(link):
    with pytest.raises(ValidationError):
        registry.tool("FB_PUBLISH_PAGE_POST").args.model_validate({"message": "Hello", "link": link})


@pytest.mark.parametrize("comment", ["Are you open on Sunday?", "are you open on...", "Are you open\non Sunday"])
async def test_an_answer_goes_under_the_comment_the_card_quoted(fake, comment):
    assert await run_tool(fake, "FB_REPLY_TO_COMMENT", **ANSWER | {"comment": comment}) == "Answered, as the Page."
    assert body(fake.requests[-1]) == {"message": "Yes, from 9."}


@pytest.mark.parametrize("comment", ["Where are you?", "Are", "on Sunday?"])
async def test_nothing_is_posted_under_another_comment(fake, comment):
    assert "Nothing was done" in await run_tool(fake, "FB_REPLY_TO_COMMENT", **ANSWER | {"comment": comment})
    assert [r.method for r in fake.requests] == ["GET"]


@pytest.mark.parametrize("comment_id", ["me", "10_5/../me", "10_5?fields=x", "_1", ""])
def test_only_a_comments_id_becomes_part_of_the_address(comment_id):
    with pytest.raises(ValidationError):
        registry.tool("FB_REPLY_TO_COMMENT").args.model_validate(ANSWER | {"comment_id": comment_id})


@pytest.mark.parametrize(("code", "said"), [(200, "needs a role on it"), (10, "needs a role on it"), (506, "same text"), (368, "blocked this kind of action"), (1609005, "behind that link")])
async def test_a_refused_post_says_why_in_our_words(fake, code, said):
    fake.on("POST", f"{V}/me/feed", no(code))

    text = await run_tool(fake, "FB_PUBLISH_PAGE_POST", message="Hello")

    assert text.startswith("Nothing was posted: ") and said in text and "secret provider words" not in text


@pytest.mark.parametrize(("answer", "failure", "status"), [
    (no(190), "refused", 401), (no(102), "refused", 401), (no(80001), "unavailable", 429), (no(4, 403), "unavailable", 429), (no(100, error_subcode=33), "refused", 404),
    (no(100), "refused", 400), (httpx.Response(400, text="<html>"), "refused", 400)])
async def test_the_code_says_what_the_status_does_not(fake, answer, failure, status):
    fake.on("POST", f"{V}/me/feed", answer)
    with pytest.raises(oauth.ProviderError) as failed:
        await run_tool(fake, "FB_PUBLISH_PAGE_POST", message="Hello")
    assert (failed.value.failure, failed.value.status) == (failure, status)


@pytest.mark.parametrize("answer", [no(2, 500), no(1), 500, {}])
async def test_a_post_facebook_broke_on_may_be_out(fake, answer):
    fake.on("POST", f"{V}/me/feed", answer)
    with pytest.raises(OutcomeUnknownError):
        await run_tool(fake, "FB_PUBLISH_PAGE_POST", message="Hello")


# --- a post with pictures from Google Drive ---

DRIVE = "/drive/v3/files"
TWO = {"message": "Đắc nhân tâm", "pictures": [{"file_id": "d1", "name": "dn1.jpeg"}, {"file_id": "d2", "name": "dn2.png"}]}


class Pictures(FakeGoogle):
    """A Drive that answers a file's description, or its bytes for `alt=media`; and a Page that keeps what was uploaded, unpublished."""

    def __init__(self) -> None:
        super().__init__()
        self.uploads: list[bytes] = []
        self.put("d1", "dn1.jpeg", "image/jpeg", b"one")
        self.put("d2", "dn2.png", "image/png", b"two")
        self.on("POST", f"{V}/me/photos", self.uploaded)
        self.on("POST", f"{V}/me/feed", {"id": "10_6"})

    def put(self, file_id: str, name: str, mime: str, content: bytes, size: int | None = None) -> None:
        about = {"id": file_id, "name": name, "mimeType": mime, "size": str(len(content) if size is None else size)}
        self.on("GET", f"{DRIVE}/{file_id}", lambda r: httpx.Response(200, content=content) if query(r).get("alt") == ["media"] else about)

    def uploaded(self, request: httpx.Request) -> dict:
        self.uploads.append(request.content)
        return {"id": "p1" if b"one" in request.content else "p2"}


async def post_pictures(fake: FakeGoogle, **args) -> str:
    made = registry.tool("FB_PUBLISH_PAGE_PHOTOS").args.model_validate(TWO | args)
    return await CARRYING_RUNNERS["FB_PUBLISH_PAGE_PHOTOS"]("drive-token", "page-token", made, httpx.MockTransport(fake.handle), 5.0, KEY)


async def test_pictures_go_up_unpublished_and_one_post_shows_them_in_order():
    fake = Pictures()

    assert await post_pictures(fake) == "Posted with 2 pictures: https://www.facebook.com/10_6"

    assert len(fake.uploads) == 2
    for upload in fake.uploads:
        assert b'name="published"\r\n\r\nfalse' in upload and b'name="source"' in upload and b"dn1" not in upload and b"dn2" not in upload
    [post] = fake.sent("POST", "/me/feed")
    assert parse_qs(post.content.decode()) == {
        "message": ["Đắc nhân tâm"], "attached_media[0]": ['{"media_fbid": "p1"}'], "attached_media[1]": ['{"media_fbid": "p2"}']}
    assert fake.requests[-1] is post, "the post is the last call: whatever fails before it, nobody saw anything"
    tokens = {(r.url.host, r.headers["authorization"]) for r in fake.requests}
    assert tokens == {("www.googleapis.com", "Bearer drive-token"), ("graph.facebook.com", "Bearer page-token")}, "neither provider sees the other's token"


@pytest.mark.parametrize(("name", "mime", "size", "said"), [
    ("payslip.jpeg", "image/jpeg", None, "payslip.jpeg"), ("dn2.png", "video/mp4", None, "video/mp4"), ("dn2.png", "image/heif", None, "image/heif"),
    ("dn2.png", "application/pdf", None, "PDF"), ("dn2.png", "image/png", 4_000_001, "4 MB")])
async def test_one_picture_that_cannot_go_up_stops_the_post_before_anything_is_uploaded(name, mime, size, said):
    fake = Pictures()
    fake.put("d2", name, mime, b"two", size)

    text = await post_pictures(fake)

    assert text.startswith("Nothing was ") and said in text and not [r for r in fake.requests if r.method == "POST"]


async def test_a_picture_that_is_not_there_is_named():
    fake = Pictures()
    fake.on("GET", f"{DRIVE}/d2", 404)
    text = await post_pictures(fake)
    assert text.startswith("Nothing was posted") and "dn2.png" in text and "dn1.jpeg" not in text


async def test_a_picture_that_grew_since_it_was_looked_at_is_not_read_to_its_end(monkeypatch):
    monkeypatch.setattr(facebook_media, "_MOST_PICTURE", 3)
    fake = Pictures()
    fake.put("d2", "dn2.png", "image/png", b"longer", size=3)
    assert "larger than" in await post_pictures(fake) and not fake.sent("POST", "/me/feed")


@pytest.mark.parametrize("answer", [500, no(1), {}, httpx.ReadTimeout("slow")])
async def test_an_upload_that_broke_is_not_a_post_that_may_be_out(answer):
    """Unlike the post itself: a picture that went up unpublished is seen by nobody, so "it may have been posted" would be wrong."""
    fake = Pictures()
    fake.on("POST", f"{V}/me/photos", answer)
    with pytest.raises(oauth.ProviderError) as failed:
        await post_pictures(fake)
    assert failed.value.failure == "unavailable" and not fake.sent("POST", "/me/feed")


@pytest.mark.parametrize("answer", [500, {}])
async def test_a_post_with_pictures_facebook_broke_on_may_be_out(answer):
    fake = Pictures()
    fake.on("POST", f"{V}/me/feed", answer)
    with pytest.raises(OutcomeUnknownError):
        await post_pictures(fake)


@pytest.mark.parametrize(("path", "code", "said"), [("photos", 324, "could not read one of the pictures"), ("photos", 200, "needs a role on it"), ("feed", 506, "same text")])
async def test_refused_pictures_say_why(path, code, said):
    fake = Pictures()
    fake.on("POST", f"{V}/me/{path}", no(code))
    text = await post_pictures(fake)
    assert text.startswith("Nothing was posted: ") and said in text


async def test_ten_pictures_go_up_a_few_at_a_time_and_stop_at_the_first_failure():
    fake, now, most = Pictures(), 0, 0
    ten = [{"file_id": f"n{at}", "name": f"{at}.png"} for at in range(10)]
    for one in ten:
        fake.put(one["file_id"], one["name"], "image/png", b"x")

    class Slow(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            nonlocal now, most
            if request.url.path.endswith("/me/photos"):
                now, most = now + 1, max(most, now + 1)
                await asyncio.sleep(0.01)
                now -= 1
                if len(fake.sent("POST", "/me/photos")) >= 3:
                    fake.on("POST", f"{V}/me/photos", no(324))
            await request.aread()
            return fake.handle(request)

    made = registry.tool("FB_PUBLISH_PAGE_PHOTOS").args.model_validate({"message": "Ten", "pictures": ten})
    text = await CARRYING_RUNNERS["FB_PUBLISH_PAGE_PHOTOS"]("d", "p", made, Slow(), 5.0, KEY)

    assert text.startswith("Nothing was posted") and 1 < most <= 3 and len(fake.sent("POST", "/me/photos")) < 10


@pytest.mark.parametrize("pictures", [[], [{"file_id": "d1", "name": "a"}] * 2, [{"file_id": f"d{n}", "name": "a"} for n in range(11)], [{"file_id": "d1"}], [{"file_id": "../me", "name": "a"}]])
def test_a_post_takes_one_to_ten_different_pictures_each_with_its_name(pictures):
    with pytest.raises(ValidationError):
        registry.tool("FB_PUBLISH_PAGE_PHOTOS").args.model_validate(TWO | {"pictures": pictures})


async def test_pictures_that_take_too_long_are_not_posted_and_that_is_known(monkeypatch):
    """Our own limit runs out before the host's, whose answer could only be "it may have been posted"."""
    monkeypatch.setattr(facebook_media, "_CARRYING_SECONDS", 0.02)
    fake = Pictures()

    async def slow(request):
        await asyncio.sleep(1)

    made = registry.tool("FB_PUBLISH_PAGE_PHOTOS").args.model_validate(TWO)
    text = await CARRYING_RUNNERS["FB_PUBLISH_PAGE_PHOTOS"]("d", "p", made, httpx.MockTransport(slow), 5.0, KEY)
    assert text.startswith("Nothing was posted: carrying the pictures took too long") and not fake.requests
    for tool_id in CARRYING_RUNNERS:
        assert registry.tool(tool_id).timeout_seconds >= 45


# --- a post with a video from Google Drive ---

CLIP = {"message": "Đắc nhân tâm", "video": {"file_id": "v1", "name": "intro.mp4"}}
FILM = bytes(range(25))


class Film(FakeGoogle):
    """A Drive that gives the bytes asked for, and Facebook's upload: it says which bytes come next, and publishes at `finish`."""

    def __init__(self, asks: int = 10) -> None:
        super().__init__()
        self.got, self.asks, self.film = bytearray(), asks, FILM
        self.about = {"id": "v1", "name": "intro.mp4", "mimeType": "video/mp4", "size": str(len(FILM))}
        self.on("GET", f"{DRIVE}/v1", self.drive)
        self.on("POST", f"{V}/me/videos", self.upload)
        self.finish: object = {"success": True}

    def drive(self, request: httpx.Request):
        if query(request).get("alt") != ["media"]:
            return self.about
        return httpx.Response(200, content=self.film)

    def upload(self, request: httpx.Request):
        phase = next(one for one in ("start", "transfer", "finish") if f"{one}".encode() in request.content.split(b"upload_phase")[1][:40])
        self.phases = [*getattr(self, "phases", []), phase]
        if phase == "finish":
            self.form = parse_qs(request.content.decode())
            return self.finish
        if phase == "transfer":
            self.got += request.content.split(b"application/octet-stream\r\n\r\n")[1].rsplit(b"\r\n--", 1)[0]
        else:
            assert parse_qs(request.content.decode())["file_size"] == ["25"]
        return {"upload_session_id": "s1", "video_id": "77", "start_offset": str(len(self.got)), "end_offset": str(min(len(self.got) + self.asks, len(FILM)))}


async def post_video(fake: FakeGoogle) -> str:
    made = registry.tool("FB_PUBLISH_PAGE_VIDEO").args.model_validate(CLIP)
    return await CARRYING_RUNNERS["FB_PUBLISH_PAGE_VIDEO"]("drive-token", "page-token", made, httpx.MockTransport(fake.handle), 5.0, KEY)


@pytest.mark.parametrize(("asks", "part", "parts"), [(10, 100, 3), (25, 100, 1), (25, 7, 4)])
async def test_a_video_goes_up_in_parts_and_only_the_last_call_publishes_it(monkeypatch, asks, part, parts):
    monkeypatch.setattr(facebook_media, "_PART", part)
    fake = Film(asks)

    text = await post_video(fake)

    assert text.startswith("Posted the video: https://www.facebook.com/77 ") and bytes(fake.got) == FILM
    assert fake.phases == ["start", *["transfer"] * parts, "finish"]
    assert (fake.form["description"], fake.form["upload_session_id"]) == (["Đắc nhân tâm"], ["s1"])
    assert {(r.url.host, r.headers["authorization"]) for r in fake.requests} == {("www.googleapis.com", "Bearer drive-token"), ("graph-video.facebook.com", "Bearer page-token")}


@pytest.mark.parametrize(("change", "said"), [
    ({"name": "other.mp4"}, "other.mp4"), ({"mimeType": "image/png"}, "MP4 and MOV"), ({"size": "30000001"}, "30 MB"), ({"size": "0"}, "empty")])
async def test_a_file_that_is_no_video_to_post_is_not_uploaded(change, said):
    fake = Film()
    fake.about |= change
    text = await post_video(fake)
    assert text.startswith("Nothing was ") and said in text and not [r for r in fake.requests if r.method == "POST"]


@pytest.mark.parametrize("film", [FILM[:-1], FILM + b"x", b""])
async def test_a_video_that_changed_while_it_was_read_is_not_published(film):
    fake = Film()
    fake.film = film
    assert "changed in Google Drive" in await post_video(fake) and "finish" not in fake.phases


async def test_drive_is_asked_for_the_file_once_however_many_parts_go_up():
    """Seen live: a request to Drive for each part of about 1 MB took half of the 33 seconds."""
    fake = Film(asks=1)
    await post_video(fake)
    assert len(fake.phases) == 27 and len([r for r in fake.requests if query(r).get("alt") == ["media"]]) == 1


async def test_a_drive_that_fails_in_the_middle_is_not_taken_for_facebook():
    async def broken():
        yield FILM[:12]
        raise httpx.ReadError("gone")

    fake = Film()
    fake.on("GET", f"{DRIVE}/v1", lambda r: fake.about if query(r).get("alt") != ["media"] else httpx.Response(200, content=broken()))
    with pytest.raises(SourceError) as failed:
        await post_video(fake)
    assert failed.value.cause.provider == "google" and "finish" not in fake.phases


@pytest.mark.parametrize("answer", [500, {}, httpx.ReadTimeout("slow"), {"upload_session_id": "s1", "video_id": "77", "start_offset": "0", "end_offset": "10"}])
async def test_an_upload_that_broke_or_goes_round_in_circles_ends_with_nothing_posted(answer):
    fake = Film()
    fake.on("POST", f"{V}/me/videos", answer)
    with pytest.raises(oauth.ProviderError) as failed:
        await post_video(fake)
    assert failed.value.failure == "unavailable" and len(fake.requests) < 6


@pytest.mark.parametrize("answer", [httpx.Response(500), {}, {"success": False}])
async def test_a_video_whose_last_call_broke_may_be_out(answer):
    fake = Film()
    fake.finish = answer
    with pytest.raises(OutcomeUnknownError):
        await post_video(fake)


@pytest.mark.parametrize(("code", "said"), [(352, "kind of video"), (6000, "could not use the video"), (200, "needs a role on it")])
async def test_a_refused_video_says_why(code, said):
    fake = Film()
    fake.finish = no(code)
    text = await post_video(fake)
    assert text.startswith("Nothing was posted: ") and said in text


# --- the account ---

class Provider:
    """Facebook's sign-in, one person's Pages and permissions, and a Page's feed, which takes only a Page's token."""

    def __init__(self) -> None:
        self.pages, self.requests, self.alive = [SHOP], [], True
        self.granted = list(FACEBOOK.method.scopes)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, token = request.url.path.removeprefix(V), request.headers.get("authorization", "").removeprefix("Bearer ")
        if path == "/oauth/access_token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert (form["client_id"], form["client_secret"]) == ("id", "sec")
            if form["grant_type"] == "authorization_code":
                return httpx.Response(200, json={"access_token": "short", "token_type": "bearer", "expires_in": 3600})
            assert (form["grant_type"], form["fb_exchange_token"]) == ("fb_exchange_token", "short")
            return httpx.Response(200, json={"access_token": "long", "token_type": "bearer", "expires_in": 5_183_944})
        if request.method == "DELETE":
            return httpx.Response(200, json={"success": True}) if (path, token) == ("/77/permissions", "id|sec") else no(190)
        if path == "/me/feed":
            return httpx.Response(200, json={"data": []} if request.method == "GET" else {"id": "10_6"}) if token.startswith("page-") and self.alive else no(190)
        assert token == "long", "a Page's token taken with a short sign-in stops within hours"
        if path == "/me/permissions":
            return httpx.Response(200, json={"data": [{"permission": one, "status": "granted" if one in self.granted else "declined"} for one in FACEBOOK.method.scopes]})
        if path == "/me/accounts":
            at = int(query(request).get("after", ["0"])[0])
            more = {"cursors": {"after": str(at + 1)}} | ({"next": "https://graph.facebook.com/more"} if at + 1 < len(self.pages) else {})
            return httpx.Response(200, json={"data": self.pages[at:at + 1], "paging": more})
        return httpx.Response(200, json={"id": "77"})


@pytest.fixture
def provider(monkeypatch):
    real, found = registry._APPS, Provider()
    found.memory, found.flows = configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="facebook", facebook_app_id="id", facebook_app_secret="sec")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


async def finish(started) -> flows.Completed:
    state = parse_qs(urlsplit(started.authorize_url).query)["state"][0]
    return await flows.complete_connect({"state": state, "code": "the-code"}, started.cookie)


async def connect(who=ANA, scope="personal") -> flows.Completed:
    return await finish(await flows.start_connect(who, "facebook", scope, "/#/apps/facebook"))


async def test_one_page_is_connected_at_once_and_only_its_own_token_is_kept(provider):
    started = await flows.start_connect(ANA, "facebook", "personal", "/#/apps/facebook")
    asked = {k: v[0] for k, v in parse_qs(urlsplit(started.authorize_url).query).items()}
    done = await finish(started)

    assert set(asked["scope"].split(",")) == set(FACEBOOK.method.scopes) and asked["auth_type"] == "rerequest" and "code_challenge" not in asked
    assert (done.connection.name, done.connection.provider_account_id) == ("Acme Shop", "77/10") and done.redirect() == "/#/apps/facebook?connected=facebook"
    row, vault = provider.memory.rows[done.connection.id], Vault.from_settings(host.settings())
    assert {vault.open(row[name])[0] for name in ("sealed_secret", "sealed_access_token")} == {"page-shop"} and row["access_expires_at"] is None


async def test_of_several_pages_the_person_picks_one_and_the_rest_are_forgotten(provider):
    provider.pages = [SHOP, CAFE]
    done = await connect()

    assert provider.memory.rows == {} and done.redirect() == f"/#/apps/facebook?choose={done.choose}&app=facebook"
    assert "page-" not in json.dumps(provider.flows.values), "the tokens wait sealed"
    assert await flows.choices(ANA, "facebook", done.choose) == (("77/10", "Acme Shop"), ("77/11", "Acme Cafe"))
    picked = await flows.choose(ANA, "facebook", done.choose, "77/11")
    assert (picked.name, picked.owner, picked.in_use) == ("Acme Cafe", "ana", True) and set(picked.granted_scopes) == set(FACEBOOK.method.scopes)
    assert provider.flows.values == {}
    with pytest.raises(manage.AccountNotFoundError):
        await flows.choose(ANA, "facebook", done.choose, "77/10")


@pytest.mark.parametrize("who", [BAO, Identity(tenant="other", principal="ana", can_manage_team=True)])
async def test_somebody_elses_choice_is_not_there(provider, who):
    provider.pages = [SHOP, CAFE]
    done = await connect()

    with pytest.raises(manage.AccountNotFoundError):
        await flows.choices(who, "facebook", done.choose)
    with pytest.raises(manage.AccountNotFoundError):
        await flows.choose(who, "facebook", done.choose, "77/10")
    assert provider.memory.rows == {}


async def test_a_choice_is_never_a_page_that_was_not_offered_nor_a_flow(provider):
    provider.pages = [SHOP, CAFE]
    done = await connect()

    with pytest.raises(manage.AccountNotFoundError):
        await flows.choose(ANA, "facebook", done.choose, "77/12")
    assert (await flows.complete_connect({"state": done.choose, "code": "c"}, "x")).error == "expired"
    assert await flows.choices(ANA, "facebook", done.choose), "a wrong pick does not spend it"


async def test_a_page_for_the_team_is_picked_only_by_who_may_still_manage_it(provider):
    provider.pages = [SHOP, CAFE]
    done = await connect(BOSS, "team")

    with pytest.raises(flows.ConnectRefusedError):
        await flows.choose(Identity("acme", "boss", can_manage_team=False), "facebook", done.choose, "77/10")
    assert (await flows.choose(BOSS, "facebook", done.choose, "77/10")).scope == "team"


async def test_with_no_page_shared_nothing_is_connected(provider):
    provider.pages = []
    assert (await connect()).error == "nothing_shared" and provider.memory.rows == {}


async def test_reconnecting_does_not_ask_which_page_again(provider):
    first = (await connect()).connection
    provider.pages = [CAFE, SHOP]

    done = await finish(await flows.start_reconnect(ANA, first.id, "/#/apps/facebook"))
    provider.pages = [CAFE, {"id": "12", "name": "Third", "access_token": "page-third"}]
    gone = await finish(await flows.start_reconnect(ANA, first.id, "/#/apps/facebook"))

    assert done.connection.id == first.id and gone.error == "other_account" and len(provider.memory.rows) == 1


async def listed(connection) -> object:
    return await runner.run(ANA, "FB_LIST_PAGE_POSTS", registry.tool("FB_LIST_PAGE_POSTS").args.model_validate({}), connection_id=connection.id, call_id="c1")


async def test_a_permission_that_was_unticked_stops_its_tools_only(provider):
    provider.granted.remove("pages_read_user_content")
    connection = (await connect()).connection
    post = registry.tool("FB_PUBLISH_PAGE_POST").args.model_validate({"message": "Hello"})

    assert (await listed(connection)).kind == "missing_scope"
    provider.requests.clear()
    await runner.run(ANA, "FB_PUBLISH_PAGE_POST", post, connection_id=connection.id, call_id="c2")
    assert [r.method for r in provider.requests] == ["POST"]


async def test_access_taken_back_on_facebook_needs_the_person_again_and_is_not_renewed(provider):
    connection = (await connect()).connection
    assert await listed(connection) == "No posts yet."
    provider.alive = False
    provider.requests.clear()

    assert (await listed(connection)).kind == "needs_reconnect"
    assert [r.url.path for r in provider.requests] == [f"{V}/me/feed"], "Facebook has no refresh to ask for"


async def test_disconnecting_the_last_page_of_a_sign_in_withdraws_it_and_not_before(provider):
    """Withdrawing ends every Page the same person connected, so one that is still used would stop working."""
    shop = (await connect()).connection
    provider.pages = [CAFE]
    cafe = (await connect(BOSS, "team")).connection

    first = await manage.disconnect(ANA, shop.id)
    assert (first.revoked_at_provider, first.still_used) == (None, True) and not [r for r in provider.requests if r.method == "DELETE"]
    assert (await manage.disconnect(BOSS, cafe.id)).revoked_at_provider is True


async def test_disconnecting_says_withdrawn_only_when_facebook_does(provider, monkeypatch):
    connection = (await connect()).connection
    monkeypatch.setattr(provider.memory, "rows", {k: v | {"provider_account_id": "78/10"} for k, v in provider.memory.rows.items()})

    assert (await manage.disconnect(ANA, connection.id)).revoked_at_provider is False
