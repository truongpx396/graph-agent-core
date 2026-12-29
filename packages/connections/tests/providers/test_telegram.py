"""Telegram through a person's own bot: a pasted token is checked first, a send goes to the chat the card named, and the token, which is in every URL, leaks nowhere."""
import logging

import httpx
import pytest
from pydantic import ValidationError

from connected_apps import flows, manage, runner
from connected_apps.catalog import registry
from connected_apps.host import Identity
from connected_apps.providers import OutcomeUnknownError, oauth

from .. import memory
from .google import body, query

ANA = Identity(tenant="acme", principal="ana", can_manage_team=False)
TOKEN = memory.TELEGRAM_TOKEN
BAO = {"id": 42, "type": "private", "first_name": "Bao", "last_name": "Tran", "username": "bao"}
NEWS = {"id": -1001234567890, "type": "channel", "title": "Acme News", "username": "acme_news", "description": "What is new"}
SEND = {"chat_id": "42", "chat_name": "Bao Tran (@bao)", "text": "Hello", "silent": None}


def no(code: int, description: str, **parameters) -> httpx.Response:
    return httpx.Response(code, json={"ok": False, "error_code": code, "description": description, **({"parameters": parameters} if parameters else {})})


class Bot:
    """The Bot API for one token. `answers` replaces a method's answer."""

    def __init__(self) -> None:
        self.token, self.answers, self.requests = TOKEN, {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        _, token, method = request.url.path.split("/")
        if token != f"bot{self.token}":
            return no(401, "Unauthorized")
        if method in self.answers:
            answer = self.answers[method]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if method == "getMe":
            return self.ok({"id": 123456789, "is_bot": True, "first_name": "Helper", "username": "helper_bot"})
        if method == "getChat":
            chat = {"42": BAO, "@acme_news": NEWS}.get(query(request)["chat_id"][0])
            return self.ok(chat) if chat else no(400, "Bad Request: chat not found")
        return self.ok({"message_id": 7})

    @staticmethod
    def ok(result) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": result})

    def sent(self) -> list[dict]:
        return [body(r) for r in self.requests if r.url.path.endswith("/sendMessage")]


@pytest.fixture
def bot(monkeypatch):
    real, found = registry._APPS, Bot()
    found.memory, _ = memory.configure(monkeypatch, transport=httpx.MockTransport(found), connected_apps_enabled="telegram")
    monkeypatch.setattr(registry, "_APPS", real)
    return found


async def connect():
    return await flows.connect_secret(ANA, "telegram", "personal", TOKEN)


async def call(tool_id: str, connection=None, **args):
    connection = connection or await connect()
    return await runner.run(ANA, tool_id, registry.tool(tool_id).args.model_validate(args), connection_id=connection.id, call_id="c1")


# --- the token ---

async def test_a_token_telegram_knows_is_kept_under_its_bots_name(bot):
    connection = await connect()

    assert (connection.name, connection.provider_account_id, connection.in_use) == ("@helper_bot", "123456789", True)
    assert [r.url.path for r in bot.requests] == [f"/bot{TOKEN}/getMe"] and "authorization" not in bot.requests[0].headers


@pytest.mark.parametrize("answer", [no(401, "Unauthorized"), no(404, "Not Found")])
async def test_a_token_telegram_refuses_is_not_kept(bot, answer):
    bot.answers["getMe"] = answer

    with pytest.raises(flows.ConnectRefusedError) as refused:
        await connect()

    assert refused.value.status == 422 and "did not accept this bot token" in str(refused.value) and bot.memory.rows == {}


@pytest.mark.parametrize("pasted", ["hello", "123456789:short", f"{TOKEN}/../../x", f"{TOKEN}?a=b", f"see {TOKEN}"])
async def test_what_is_not_a_token_never_becomes_part_of_a_url(bot, pasted):
    with pytest.raises(flows.ConnectRefusedError) as refused:
        await flows.connect_secret(ANA, "telegram", "personal", pasted)

    assert refused.value.status == 422 and bot.requests == []


async def test_telegram_not_answering_is_not_a_bad_token(bot):
    bot.answers["getMe"] = httpx.Response(502)

    with pytest.raises(flows.ConnectRefusedError) as refused:
        await connect()
    assert refused.value.status == 409 and "did not answer" in str(refused.value)


async def test_a_new_token_of_the_same_bot_repairs_the_same_account(bot):
    first = await connect()
    bot.token = "123456789" + ":AAHanothertokenabcdefghijklmnopqrstu"
    assert (await call("TELEGRAM_GET_BOT", first)).kind == "needs_reconnect"

    again = await flows.connect_secret(ANA, "telegram", "personal", bot.token)

    assert again.id == first.id and "@helper_bot" in await call("TELEGRAM_GET_BOT", again)


async def test_disconnecting_forgets_the_token_and_does_not_claim_it_was_withdrawn(bot):
    connection = await connect()
    asked = len(bot.requests)

    assert (await manage.disconnect(ANA, connection.id)).revoked_at_provider is None
    assert bot.memory.rows == {} and len(bot.requests) == asked


async def test_the_token_is_in_no_log_line_though_it_is_in_every_url(bot, caplog):
    """`httpx` logs each URL at INFO."""
    with caplog.at_level(logging.DEBUG):
        connection = await connect()
        await call("TELEGRAM_SEND_MESSAGE", connection, **SEND)

    assert "/sendMessage" in caplog.text and TOKEN not in caplog.text and TOKEN.split(":")[1] not in caplog.text


# --- the tools ---

@pytest.mark.parametrize(("given", "said"), [
    ("42", "id 42 | Bao Tran (@bao) | a direct chat with one person"), (42, "id 42 | Bao"), ("@acme_news", "Acme News (@acme_news) | a channel\nAbout: What is new"),
    ("https://t.me/acme_news", "Acme News")])
async def test_a_chat_is_named_by_its_number_its_name_or_its_link(bot, given, said):
    assert said in await call("TELEGRAM_GET_CHAT", chat_id=given)


@pytest.mark.parametrize("given", ["Bao", "@a", "https://example.com/acme_news", "https://t.me/+AbCdEf", "42; 43", ""])
def test_what_names_no_chat_is_refused(given):
    with pytest.raises(ValidationError):
        registry.tool("TELEGRAM_GET_CHAT").args.model_validate({"chat_id": given})


async def test_a_message_is_sent_as_it_reads_on_the_card(bot):
    text = await call("TELEGRAM_SEND_MESSAGE", **SEND | {"text": "<b>9 & 10</b> *now* https://example.com", "silent": True})

    assert text == "Sent to Bao Tran (@bao)."
    assert bot.sent() == [{"chat_id": "42", "text": "<b>9 & 10</b> *now* https://example.com", "disable_notification": True, "link_preview_options": {"is_disabled": True}}]


async def test_nothing_is_sent_when_the_chat_is_not_the_one_the_card_named(bot):
    assert "Nothing was done" in await call("TELEGRAM_SEND_MESSAGE", **SEND | {"chat_id": "@acme_news"}) and bot.sent() == []


def test_a_text_too_long_is_refused_not_cut():
    with pytest.raises(ValidationError):
        registry.tool("TELEGRAM_SEND_MESSAGE").args.model_validate(SEND | {"text": "x" * 4_097})


@pytest.mark.parametrize(("answer", "said"), [
    (no(403, "Forbidden: bot can't initiate conversation with a user"), "press Start"), (no(403, "Forbidden: bot was blocked by the user"), "not blocked it"),
    (no(400, "Bad Request: need administrator rights in the channel chat"), "an administrator"),
    (no(400, "Bad Request: group chat was upgraded to a supergroup chat", migrate_to_chat_id=-1009), "now -1009")])
async def test_a_send_telegram_does_not_allow_says_what_to_do(bot, answer, said):
    bot.answers["sendMessage"] = answer

    text = await call("TELEGRAM_SEND_MESSAGE", **SEND)

    assert text.startswith("Nothing was sent: ") and said in text


async def test_a_chat_the_bot_cannot_see_says_how_it_can(bot):
    assert "press Start" in await call("TELEGRAM_GET_CHAT", chat_id="7") and "press Start" in await call("TELEGRAM_SEND_MESSAGE", **SEND | {"chat_id": "7"})


@pytest.mark.parametrize("answer", [httpx.Response(502), no(500, "Internal Server Error"), httpx.ReadTimeout("slow")])
async def test_a_send_with_no_clear_answer_may_have_gone(bot, answer):
    bot.answers["sendMessage"] = answer

    with pytest.raises(OutcomeUnknownError) as unknown:
        await call("TELEGRAM_SEND_MESSAGE", **SEND)
    assert TOKEN not in str(unknown.value)


async def test_too_many_messages_is_try_later_and_nothing_was_sent(bot):
    bot.answers["sendMessage"] = no(429, "Too Many Requests: retry after 5", retry_after=5)

    assert (await call("TELEGRAM_SEND_MESSAGE", **SEND)).kind == "provider_unavailable"


def test_telegram_needs_no_client_and_is_no_oauth_provider():
    assert "telegram" not in oauth.PROVIDERS


async def test_a_chat_that_cannot_be_found_is_asked_for_and_a_moved_one_is_looked_up(bot):
    """The model went on guessing after a lookup that only said what a bot cannot see."""
    assert "ask the person for the chat's number" in await call("TELEGRAM_GET_CHAT", chat_id="@minh")
    bot.answers["getChat"] = no(400, "Bad Request: group chat was upgraded", migrate_to_chat_id=-1009)
    moved = await call("TELEGRAM_GET_CHAT", chat_id="-9")
    assert "is now -1009. Look that one up" in moved and "ask the person" not in moved
