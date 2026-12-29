"""Telegram: which bot a pasted token is, and what runs the tools (`catalog/telegram.py`). Read 2026-12-27 on core.telegram.org/bots/api.

The token is part of every URL. So nothing here puts a URL in an error, the token's shape is checked before it becomes part of one, and `httpx`, which logs
the URL of every call at INFO, is given the package's scrub filter.

Nothing here reads the bot's updates: a person's bot may already serve another program, and reading them would take them away from it.
"""
import re
import uuid
from collections.abc import Mapping
from typing import Any

import httpx

from connected_apps.catalog.telegram import GetBot, GetChat, SendMessage
from connected_apps.providers import oauth
from connected_apps.providers.api import Api, another, runner, same_words
from connected_apps.providers.types import (
    AccountInfo,
    OutcomeUnknownError,
    SecretRefusedError,
    ToolRunner,
)
from connected_apps.scrub import get_logger

BASE = "https://api.telegram.org"
_TOKEN = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,64}", re.ASCII)
_CANNOT_SEE = ("this bot cannot see that chat. A person has to open the bot and press Start before it can write to them, and a group or a channel has to add it first")
_MAY_NOT_WRITE = ("this bot may not write there. A person must have started it and not blocked it; in a group it must be a member that may write, and in a "
                  "channel an administrator")

get_logger("httpx")


class TelegramRefusedError(oauth.ProviderError):
    """`why` is for the person, in our words. Telegram documents none of its own, so only their gist is read, and one we do not know stays a plain refusal."""

    def __init__(self, why: str, status: int) -> None:
        self.why = why
        super().__init__("telegram", "refused", status)


class Telegram(Api):
    provider = "telegram"

    def _client(self) -> httpx.AsyncClient:
        if not _TOKEN.fullmatch(self.credential):
            raise oauth.ProviderError("telegram", "refused", 401)
        return httpx.AsyncClient(transport=self.transport, timeout=self.timeout, base_url=f"{BASE}/bot{self.credential}")

    def _check(self, response: httpx.Response, *, write: bool) -> None:
        if 400 <= response.status_code < 500:
            try:
                body = response.json()
            except ValueError:
                body = None
            if isinstance(body, dict):
                self.answered(body, write=write)
        super()._check(response, write=write)

    def answered(self, body: Mapping[str, Any], *, write: bool) -> None:
        if body.get("ok") is True:
            return
        code, said = body.get("error_code"), str(body.get("description")).lower()
        if not isinstance(code, int):
            return  # the HTTP status says all there is
        if code == 429:
            raise oauth.ProviderError("telegram", "unavailable", code)
        if code >= 500:
            raise OutcomeUnknownError("telegram broke on a write") if write else oauth.ProviderError("telegram", "unavailable", code)
        if code in (401, 404):  # a token that was replaced, or that never was one: the method's own path is what was not found
            raise oauth.ProviderError("telegram", "refused", 401)
        if moved := (body.get("parameters") or {}).get("migrate_to_chat_id"):
            raise TelegramRefusedError(f"the group's number is now {moved}. Look that one up", code)
        if code == 400 and "not found" in said:
            raise TelegramRefusedError(_CANNOT_SEE, code)
        if code == 403 or "rights" in said:
            raise TelegramRefusedError(_CANNOT_SEE if "initiate" in said else _MAY_NOT_WRITE, code)
        raise oauth.ProviderError("telegram", "refused", code)


async def _me(telegram: Telegram) -> dict[str, Any]:
    return dict((await telegram.read("/getMe")).get("result") or {})


def _bot_name(me: Mapping[str, Any]) -> str:
    return f"@{me['username']}" if me.get("username") else str(me.get("first_name") or me.get("id"))


async def check_token(secret: str, transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    try:
        me = await _me(Telegram("", secret, transport, timeout))
    except oauth.ProviderError as failed:
        if failed.failure == "unavailable":
            raise
        raise SecretRefusedError("Telegram did not accept this bot token. Copy the whole token from @BotFather's message.") from None
    if not me.get("id"):
        raise oauth.ProviderError("telegram", "unavailable")
    return AccountInfo(provider_account_id=str(me["id"]), display_name=_bot_name(me), granted_scopes=(), secret=secret)


def _name(chat: Mapping[str, Any]) -> str:
    """As it is given, shown on the card and compared before a send. With the public @name, which is one chat's: two people can share a name."""
    shown = str(chat.get("title") or " ".join(str(chat[part]) for part in ("first_name", "last_name") if chat.get(part)))
    handle = f"@{chat['username']}" if chat.get("username") else ""
    return f"{shown} ({handle})" if shown and handle else shown or handle or f"chat {chat.get('id')}"


async def _chat(telegram: Telegram, chat_id: str) -> dict[str, Any]:
    return dict((await telegram.read("/getChat", params={"chat_id": chat_id})).get("result") or {})


async def _get_bot(telegram: Telegram, args: GetBot, key: uuid.UUID) -> str:
    me = await _me(telegram)
    return f"The bot is {_bot_name(me)}, called {me.get('first_name')!r}. It can write to people who started it, and to the groups and channels it was added to."


async def _get_chat(telegram: Telegram, args: GetChat, key: uuid.UUID) -> str:
    try:
        chat = await _chat(telegram, args.chat_id)
    except TelegramRefusedError as refused:
        ask = " Nothing else here can find it: ask the person for the chat's number or its exact @name." if refused.why == _CANNOT_SEE else ""
        return f"Not found: {refused.why}.{ask}"
    kind = "a direct chat with one person" if chat.get("type") == "private" else f"a {chat.get('type')}"
    about = chat.get("description")
    return f"id {chat.get('id')} | {_name(chat)} | {kind}" + (f"\nAbout: {about}" if about else "")


async def _send(telegram: Telegram, args: SendMessage, key: uuid.UUID) -> str:
    try:
        name = _name(await _chat(telegram, args.chat_id))
        if not same_words(args.chat_name, name):
            return another("chat", args.chat_name, name)
        # No `parse_mode`: the text is sent as it reads on the card. No preview: Telegram would add another site's words to it.
        await telegram.write("POST", "/sendMessage", json={
            "chat_id": args.chat_id, "text": args.text, "disable_notification": bool(args.silent), "link_preview_options": {"is_disabled": True}})
    except TelegramRefusedError as refused:
        return f"Nothing was sent: {refused.why}."
    return f"Sent to {name}."


RUNNERS: dict[str, ToolRunner] = {
    "TELEGRAM_GET_BOT": runner(Telegram, "", _get_bot),
    "TELEGRAM_GET_CHAT": runner(Telegram, "", _get_chat),
    "TELEGRAM_SEND_MESSAGE": runner(Telegram, "", _send),
}
