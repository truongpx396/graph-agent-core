"""The Gmail `MailSource` (`app/adapters/outbound/gmail/source.py`) against a recorded server: the requests it makes and what it does with each answer.

The answers are the shapes Google's reference documents (history records with `messagesAdded`, `historyId`, `nextPageToken`, a 404 for a lost cursor, `messages.list` newest
first). No real account was used, so nothing here claims the real service's behaviour beyond what its reference says (specs/033 "Not verified")."""
import json
from datetime import UTC, datetime

import httpx
import pytest

from app.adapters.outbound.gmail import source as gmail
from app.adapters.outbound.gmail.source import GmailMailSource
from app.core.config import settings
from app.ports.outbound.mail import MailNotConfiguredError, MailSourceError

SINCE = datetime(2026, 12, 6, tzinfo=UTC)
SECRET = "s3cr3t-refresh-token-value"


class Server:
    """Records every request and answers from a table of (method, path) -> a response or a list of responses used in order."""

    def __init__(self, routes: dict[tuple[str, str], list[httpx.Response] | httpx.Response]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(500, json={"error": "unexpected request"})
        if isinstance(answer, list):
            return answer.pop(0)
        return answer

    def api(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "gmail.googleapis.com"]


TOKEN = ("POST", "/token")
HISTORY = ("GET", "/gmail/v1/users/me/history")
PROFILE = ("GET", "/gmail/v1/users/me/profile")
LIST = ("GET", "/gmail/v1/users/me/messages")


def ok(body: dict) -> httpx.Response:
    return httpx.Response(200, json=body)


def token(expires_in: int = 3600) -> httpx.Response:
    return ok({"access_token": "ya29.token", "expires_in": expires_in, "token_type": "Bearer"})


def source(server: Server) -> GmailMailSource:
    return GmailMailSource(transport=httpx.MockTransport(server))


@pytest.fixture(autouse=True)
def credentials(monkeypatch):
    monkeypatch.setattr(settings, "gmail_client_id", "client-id")
    monkeypatch.setattr(settings, "gmail_client_secret", "client-secret")
    monkeypatch.setattr(settings, "gmail_refresh_token", SECRET)


async def test_with_no_credentials_it_says_so_and_makes_no_request(monkeypatch):
    monkeypatch.setattr(settings, "gmail_refresh_token", "")
    server = Server({})
    with pytest.raises(MailNotConfiguredError):
        await source(server).list_new("100", since=SINCE)
    assert server.requests == []


async def test_new_mail_after_a_cursor_is_the_inbox_additions_oldest_first_and_the_next_cursor_is_the_responses():
    server = Server(
        {
            TOKEN: token(),
            HISTORY: ok(
                {
                    "history": [
                        {"id": "101", "messagesAdded": [{"message": {"id": "m1"}}, {"message": {"id": "m2"}}]},
                        {"id": "102", "messagesAdded": [{"message": {"id": "m2"}}], "labelsAdded": [{"message": {"id": "ignored"}}]},
                        {"id": "103", "messagesAdded": [{"message": {"id": "m3"}}]},
                    ],
                    "historyId": "150",
                }
            ),
        }
    )
    found = await source(server).list_new("100", since=SINCE)
    assert found.ids == ("m1", "m2", "m3") and found.cursor == "150" and found.resynced is False
    asked = server.api()[0]
    assert dict(asked.url.params) == {"startHistoryId": "100", "historyTypes": "messageAdded", "labelId": "INBOX", "maxResults": "500"}
    assert asked.headers["authorization"] == "Bearer ya29.token"


async def test_a_second_page_is_followed_and_the_cursor_comes_from_the_last_page():
    server = Server(
        {
            TOKEN: token(),
            HISTORY: [
                ok({"history": [{"id": "101", "messagesAdded": [{"message": {"id": "m1"}}]}], "nextPageToken": "p2", "historyId": "999"}),
                ok({"history": [{"id": "102", "messagesAdded": [{"message": {"id": "m2"}}]}], "historyId": "150"}),
            ],
        }
    )
    found = await source(server).list_new("100", since=SINCE)
    assert found.ids == ("m1", "m2") and found.cursor == "150"
    assert server.api()[1].url.params["pageToken"] == "p2"


async def test_nothing_new_returns_no_ids_and_the_cursor_to_keep():
    server = Server({TOKEN: token(), HISTORY: ok({"historyId": "100"})})
    found = await source(server).list_new("100", since=SINCE)
    assert found.ids == () and found.cursor == "100"


async def test_a_cursor_gmail_no_longer_has_falls_back_to_a_time_window_and_says_so():
    server = Server(
        {
            TOKEN: token(),
            HISTORY: httpx.Response(404, json={"error": {"code": 404}}),
            PROFILE: ok({"emailAddress": "team@example.com", "historyId": "777"}),
            LIST: ok({"messages": [{"id": "newest"}, {"id": "middle"}, {"id": "oldest"}]}),
        }
    )
    found = await source(server).list_new("100", since=SINCE)
    assert found.ids == ("oldest", "middle", "newest"), "Gmail lists newest first; the port says oldest first"
    assert found.cursor == "777" and found.resynced is True
    paths = [r.url.path for r in server.api()]
    assert paths.index("/gmail/v1/users/me/profile") < paths.index("/gmail/v1/users/me/messages"), "the cursor is taken BEFORE listing, so nothing that arrives meanwhile is missed"
    assert server.api()[-1].url.params["q"] == f"in:inbox after:{int(SINCE.timestamp())}"


async def test_the_first_pass_has_no_cursor_and_scans_the_window_without_calling_it_a_resync():
    server = Server({TOKEN: token(), PROFILE: ok({"historyId": "50"}), LIST: ok({"resultSizeEstimate": 0})})
    found = await source(server).list_new(None, since=SINCE)
    assert found.ids == () and found.cursor == "50" and found.resynced is False
    assert HISTORY[1] not in [r.url.path for r in server.api()]


async def test_one_access_token_serves_several_calls_until_it_is_about_to_expire():
    server = Server({TOKEN: token(), HISTORY: ok({"historyId": "1"})})
    gm = source(server)
    await gm.list_new("1", since=SINCE)
    await gm.list_new("1", since=SINCE)
    assert [r.url.path for r in server.requests].count("/token") == 1
    short = Server({TOKEN: [token(expires_in=30), token(expires_in=30)], HISTORY: ok({"historyId": "1"})})
    gm = source(short)
    await gm.list_new("1", since=SINCE)
    await gm.list_new("1", since=SINCE)
    assert [r.url.path for r in short.requests].count("/token") == 2, "a token inside the margin is not reused"


async def test_the_refresh_grant_sends_the_credentials_to_the_token_endpoint_and_only_there():
    server = Server({TOKEN: token(), HISTORY: ok({"historyId": "1"})})
    await source(server).list_new("1", since=SINCE)
    grant = server.requests[0]
    assert grant.url.host == "oauth2.googleapis.com"
    assert dict(httpx.QueryParams(grant.content.decode())) == {"grant_type": "refresh_token", "client_id": "client-id", "client_secret": "client-secret", "refresh_token": SECRET}
    assert all(SECRET not in str(r.url) and SECRET not in dict(r.headers).get("authorization", "") for r in server.api())


async def test_the_source_never_writes_to_the_mailbox():
    server = Server(
        {
            TOKEN: token(), HISTORY: httpx.Response(404, json={}), PROFILE: ok({"historyId": "7"}), LIST: ok({"messages": [{"id": "m1"}]}),
            ("GET", "/gmail/v1/users/me/messages/m1"): ok({"id": "m1", "internalDate": "0", "payload": {}}),
        }
    )
    gm = source(server)
    await gm.list_new("1", since=SINCE)
    await gm.get("m1")
    await gm.sent_thread_ids(since=SINCE)
    assert {r.method for r in server.api()} == {"GET"}


async def test_a_refused_refresh_token_is_an_error_for_the_operator_that_does_not_carry_the_secret():
    server = Server({TOKEN: httpx.Response(400, json={"error": "invalid_grant", "error_description": f"Token has been revoked {SECRET}"})})
    with pytest.raises(MailSourceError) as caught:
        await source(server).list_new("1", since=SINCE)
    assert "400" in str(caught.value) and SECRET not in str(caught.value)


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
async def test_an_api_refusal_or_outage_is_a_source_error_naming_the_status_only(status):
    server = Server({TOKEN: token(), HISTORY: httpx.Response(status, json={"error": {"message": "secret-detail"}})})
    with pytest.raises(MailSourceError) as caught:
        await source(server).list_new("1", since=SINCE)
    assert str(status) in str(caught.value) and "secret-detail" not in str(caught.value)


async def test_an_unreadable_answer_and_a_dead_network_are_source_errors_too():
    with pytest.raises(MailSourceError):
        await source(Server({TOKEN: token(), HISTORY: httpx.Response(200, content=b"<html>not json</html>")})).list_new("1", since=SINCE)

    def dead(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(MailSourceError, match="could not be reached"):
        await GmailMailSource(transport=httpx.MockTransport(dead)).list_new("1", since=SINCE)


async def test_a_message_is_fetched_in_full_format_and_parsed():
    body = {
        "id": "m1", "threadId": "t1", "internalDate": "1796601600000",
        "payload": {"mimeType": "text/plain", "headers": [{"name": "From", "value": "Ann <ann@example.com>"}, {"name": "Subject", "value": "Hi"}], "body": {"data": "aGVsbG8"}},
    }
    server = Server({TOKEN: token(), ("GET", "/gmail/v1/users/me/messages/m1"): ok(body)})
    message = await source(server).get("m1")
    assert message is not None and message.sender == "ann@example.com" and message.subject == "Hi" and message.text == "hello"
    assert server.api()[0].url.params["format"] == "full"


async def test_a_message_that_no_longer_exists_is_none_and_an_id_that_is_not_an_id_is_never_sent():
    gone = Server({TOKEN: token(), ("GET", "/gmail/v1/users/me/messages/m1"): httpx.Response(404, json={})})
    assert await source(gone).get("m1") is None
    none = Server({})
    assert await source(none).get("../settings") is None
    assert await source(none).get("a/b") is None
    assert none.requests == []


def test_the_page_cap_is_the_documented_bound(monkeypatch):
    assert gmail._PAGE_CAP * gmail._PAGE == 10_000


async def test_past_the_page_cap_the_cursor_stops_at_the_last_record_read(monkeypatch):
    monkeypatch.setattr(gmail, "_PAGE_CAP", 2)
    server = Server(
        {
            TOKEN: token(),
            HISTORY: [
                ok({"history": [{"id": "101", "messagesAdded": [{"message": {"id": "m1"}}]}], "nextPageToken": "p2", "historyId": "9000"}),
                ok({"history": [{"id": "102", "messagesAdded": [{"message": {"id": "m2"}}]}], "nextPageToken": "p3", "historyId": "9000"}),
            ],
        }
    )
    found = await source(server).list_new("100", since=SINCE)
    assert found.ids == ("m1", "m2") and found.cursor == "102", "the mailbox's current id (9000) would skip what was not read"
    assert json.dumps(found.cursor)


async def test_the_threads_the_mailbox_replied_in_are_read_from_its_sent_folder_after_a_time_every_page_and_only_well_formed_ids():
    server = Server(
        {
            TOKEN: token(),
            LIST: [
                ok({"messages": [{"id": "s1", "threadId": "th1"}, {"id": "s2", "threadId": "th2"}, {"id": "s3", "threadId": "th1"}], "nextPageToken": "p2"}),
                ok({"messages": [{"id": "s4", "threadId": "bad id/../x"}, {"id": "s5", "threadId": "th3"}, {"id": "s6"}]}),
            ],
        }
    )

    threads = await source(server).sent_thread_ids(since=SINCE)

    assert threads == {"th1", "th2", "th3"}
    first, second = server.api()
    assert first.url.params["q"] == f"in:sent after:{int(SINCE.timestamp())}" and second.url.params["pageToken"] == "p2"


async def test_a_sent_folder_that_cannot_be_read_is_a_source_error():
    with pytest.raises(MailSourceError, match="the sent list"):
        await source(Server({TOKEN: token(), LIST: httpx.Response(503, json={})})).sent_thread_ids(since=SINCE)

