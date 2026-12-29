"""Telegram, through a bot the person owns: three tools (specs/038 data-model.md). What runs them is `providers/telegram.py`.

Telegram has no sign-in for another program to act as a person, so a bot's token is pasted instead. A bot cannot list the chats it is in: the person says which.
"""
import re
from collections.abc import Mapping
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.types import AppDefinition, SecretMethod, ToolDefinition

_NAMED = re.compile(r"(?:(?:https?://)?t\.me/|@)([A-Za-z]\w{3,31})/?", re.ASCII)


def _chat_id(value: str) -> str:
    if re.fullmatch(r"-?\d{1,20}", value, re.ASCII):
        return value
    found = _NAMED.fullmatch(value)
    if not found:
        raise ValueError("must be a chat's number, or the @name of a public group or channel. Nothing else finds one: ask the person for it")
    return f"@{found[1]}"


# A model writes the number as a number.
ChatId = Annotated[str, Field(coerce_numbers_to_str=True), StringConstraints(max_length=100, strip_whitespace=True), AfterValidator(_chat_id)]


class GetBot(Args):
    pass


class GetChat(Args):
    chat_id: ChatId = Field(description="The chat's number, or the @name of a public group or channel, as the person gave it")


class SendMessage(Args):
    chat_id: ChatId = Field(description="As in telegram_get_chat")
    chat_name: str = Field(max_length=300, description="Its whole name as telegram_get_chat gave it, with the @name in brackets: the person approving sees it, and it is checked")
    text: Prose = Field(min_length=1, max_length=4_096, description="Plain text")
    silent: bool | None = Field(description="True: it arrives with no sound. Null for no")


def _message(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    return rows(("To", text(args, "chat_name")), ("Message", prose(args, "text")), ("Sound", "none" if args.get("silent") is True else ""))


TELEGRAM = AppDefinition(
    id="telegram", name="Telegram", category="Communication", logo="telegram.svg", tool_prefix="TELEGRAM_",
    description="Send messages through a Telegram bot you own, to people who started it and to its groups and channels, once you approve.",
    method=SecretMethod(
        field_label="Bot token",
        help="Write /newbot to @BotFather in Telegram to make a bot, or /token to get a new token for one you have (the old one then stops working).",
    ),
    scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition("TELEGRAM_GET_BOT", "See which bot it is", "Get the name of the connected Telegram bot.", "read_only", GetBot),
        ToolDefinition(
            "TELEGRAM_GET_CHAT", "Look up a chat",
            "Get the name of a Telegram chat from its number or @name. The bot cannot list or search its chats: ask the person which one.", "read_only", GetChat,
        ),
        ToolDefinition(
            "TELEGRAM_SEND_MESSAGE", "Send a message", "Send a Telegram message as the connected bot, to a chat looked up first.", "outward", SendMessage,
            idempotency="first_layer_only", rows=_message,
            describe=lambda args, account: f"Send to {text(args, 'chat_name')} in Telegram, as the bot {account}: {prose(args, 'text')}",
        ),
    ),
)
