"""Slack: who connected, and what runs the tools of both apps (`catalog/slack.py`, `catalog/slackbot.py`). Read 2026-12-27 on docs.slack.dev.

Slack says no with HTTP 200 and `"ok": false`, so `Slack` turns its error words into what the statuses mean everywhere else. A post has no key at Slack:
only the host's own guard keeps it from being sent twice.
"""
import asyncio
import re
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from connected_apps.catalog.slack import ListConversations, SearchMessages, SendMessage
from connected_apps.catalog.slackbot import ListChannels, ReadChannel
from connected_apps.providers import oauth
from connected_apps.providers.api import Api, another, runner, same_words
from connected_apps.providers.types import AccountInfo, OutcomeUnknownError, ToolRunner

BASE = "https://slack.com/api"
_PAGES, _PAGE = 5, 200  # Slack recommends 200 a page at most; a page can come back short, or empty, and not be the last
_SHOWN, _PEOPLE = 100, 20

_NOT_THERE = frozenset({"channel_not_found", "user_not_found", "thread_not_found"})
_LATER = frozenset({"ratelimited", "rate_limited"})
# Slack's own words for these: part of the operation may have succeeded before the error was raised.
_BROKE = frozenset({"internal_error", "fatal_error", "service_unavailable", "request_timeout"})
_WHY_NOT = {
    "not_in_channel": "this account is not in that channel. The person can join it in Slack, or invite the bot there",
    "is_archived": "that channel is archived",
    "restricted_action": "the workspace's settings do not let this account post there",
}
_KINDS = {"public": "public_channel", "private": "private_channel", "direct": "im,mpim", None: "public_channel,private_channel,im,mpim"}


class SlackRefusedError(oauth.ProviderError):
    """Slack's `error`. For code to compare: `str()` never has it."""

    def __init__(self, error: str, status: int | None = None) -> None:
        self.error = error
        super().__init__("slack", "refused", status)


class Slack(Api):
    provider = "slack"

    def answered(self, body: Mapping[str, Any], *, write: bool) -> None:
        if body.get("ok") is True:
            return
        error = str(body.get("error"))
        if error in _BROKE and write:
            raise OutcomeUnknownError("slack could not say whether the write was done")
        if error in _BROKE | _LATER:
            raise oauth.ProviderError("slack", "unavailable")
        raise SlackRefusedError(error, 401 if error in oauth.SLACK_TOKEN_GONE else 404 if error in _NOT_THERE else None)


async def _account(grant: Mapping[str, Any], account_id: str, transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    """`grant` is the part of Slack's answer that holds the token: `authed_user` for a person, the answer itself for a bot."""
    access = str(grant["access_token"])
    me = await Slack(BASE, access, transport, timeout).read("/auth.test", json={})
    lasts = grant.get("expires_in")
    return AccountInfo(
        provider_account_id=account_id, display_name=f"{me.get('team') or 'Slack'} (@{me.get('user') or 'unknown'})",
        granted_scopes=tuple(one for one in str(grant.get("scope") or "").split(",") if one),
        # With no token rotation (a Slack app's own choice) there is neither a refresh token nor an end: the access token is all there is.
        secret=str(grant.get("refresh_token") or access), access_token=access,
        access_expires_at=datetime.now(UTC) + timedelta(seconds=int(lasts)) if isinstance(lasts, int | float) else None,
    )


def _workspace(tokens: Mapping[str, Any]) -> str:
    """An app installed for a whole Enterprise organisation has no one workspace, and every call would have to name one."""
    team = tokens.get("team")
    if tokens.get("is_enterprise_install") or not isinstance(team, dict) or not team.get("id"):
        raise oauth.ProviderError("slack", "refused")
    return str(team["id"])


async def identify_person(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    person = tokens.get("authed_user")
    if not isinstance(person, dict) or not (person.get("access_token") and person.get("id")):
        raise oauth.ProviderError("slack", "refused")
    return await _account(person, f"{_workspace(tokens)}/{person['id']}", transport, timeout)


async def identify_bot(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    """A workspace has one bot of an app, so the workspace is the account, whoever installed it."""
    if tokens.get("token_type") != "bot" or not tokens.get("access_token"):
        raise oauth.ProviderError("slack", "refused")
    return await _account(tokens, _workspace(tokens), transport, timeout)


def escape(text: str) -> str:
    """The three characters Slack reads as markup, `&` first: without it `<!channel>` in a text pings everyone in the channel."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def readable(text: str, names: Mapping[str, str]) -> str:
    """A message as a person sees it: mentions by name, links as links."""
    def plain(match: re.Match[str]) -> str:
        target, _, label = match[1].partition("|")
        if target.startswith("@"):
            return "@" + (names.get(target[1:]) or label or target[1:])
        if target.startswith("#"):
            return "#" + (label or target[1:])
        if target.startswith("!"):
            return label or "@" + target[1:]
        return f"{label} ({target})" if label and label != target else target

    return re.sub(r"<([^<>]+)>", plain, text).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _person(user: Mapping[str, Any]) -> str:
    """With the handle, which is one person's in a workspace: two people can be called Bao Tran, and the approval card shows this."""
    profile = user.get("profile") or {}
    shown = profile.get("display_name") or profile.get("real_name") or user.get("real_name")
    return f"{shown} (@{user.get('name')})" if shown else f"@{user.get('name')}"


async def _people(slack: Slack, ids: Iterable[str]) -> dict[str, str]:
    """The names behind some ids. One that cannot be read stays an id: it is beside a message, not the answer."""
    async def name(user: str) -> str:
        try:
            return _person((await slack.read("/users.info", params={"user": user})).get("user") or {})
        except oauth.ProviderError:
            return user

    wanted = list(dict.fromkeys(ids))[:_PEOPLE]
    return dict(zip(wanted, await asyncio.gather(*(name(user) for user in wanted)), strict=True))


async def _pages(slack: Slack, path: str, key: str, params: Mapping[str, str]) -> tuple[list[dict[str, Any]], bool]:
    """Everything of the first pages, and whether there were more."""
    found: list[dict[str, Any]] = []
    cursor = ""
    for _ in range(_PAGES):
        body = await slack.read(path, params={**params, "limit": _PAGE} | ({"cursor": cursor} if cursor else {}))
        found += body.get(key) or []
        cursor = str((body.get("response_metadata") or {}).get("next_cursor") or "")
        if not cursor:
            return found, False
    return found, True


def _name(conversation: Mapping[str, Any], names: Mapping[str, str]) -> str:
    """As it is listed, shown on the card and compared before a post."""
    if conversation.get("is_im"):
        user = str(conversation.get("user"))
        return names.get(user, user)
    return str(conversation.get("name")) if conversation.get("is_mpim") else f"#{conversation.get('name')}"


def _described(conversation: Mapping[str, Any], names: Mapping[str, str]) -> str:
    kind = "direct message" if conversation.get("is_im") else "group message" if conversation.get("is_mpim") else (
        ("private" if conversation.get("is_private") else "public") + (" channel" if conversation.get("is_member") else " channel, not joined"))
    return f"- id {conversation.get('id')} | {_name(conversation, names)} | {kind}"


async def _list(slack: Slack, types: str, name: str | None) -> str:
    found, more = await _pages(slack, "/conversations.list", "channels", {"types": types, "exclude_archived": "true"})
    names: dict[str, str] = {}
    if any(one.get("is_im") for one in found):
        # One list of everyone, not a call for each: a person has more direct messages than Slack allows calls a minute.
        names = {str(user.get("id")): _person(user) for user in (await _pages(slack, "/users.list", "members", {}))[0]}
        # Asked for one by one: whoever the list leaves out (one of Slack's own accounts, seen live) or never reached in a large workspace.
        names |= await _people(slack, (str(one["user"]) for one in found if one.get("is_im") and one.get("user") and str(one["user"]) not in names))
    wanted = (name or "").lstrip("#@").casefold()
    matching = [one for one in found if wanted in _name(one, names).casefold()]
    if not matching:
        return "Nothing matches." + (f" Only the first {len(found)} conversations were looked at." if more else "")
    matching.sort(key=lambda one: one.get("is_member") is False)
    lines = [f"{len(matching)} found:", *(_described(one, names) for one in matching[:_SHOWN])]
    if more or len(matching) > _SHOWN:
        lines.append("There are more than are listed: give a name to narrow it.")
    return "\n".join(lines)


async def _channels(slack: Slack, args: ListConversations, key: uuid.UUID) -> str:
    return await _list(slack, _KINDS[args.kind], args.name)


async def _bot_channels(slack: Slack, args: ListChannels, key: uuid.UUID) -> str:
    return await _list(slack, _KINDS["public"], args.name)


def _thread_of(message: Mapping[str, Any]) -> str:
    """What a reply to this message must name: the message that started its thread, which a search result gives only inside its link."""
    linked = re.search(r"[?&]thread_ts=([\d.]+)", str(message.get("permalink") or ""))
    return str(message.get("thread_ts") or (linked[1] if linked else message.get("ts")))


async def _messages(slack: Slack, messages: list[dict[str, Any]]) -> list[str]:
    ids = [str(m["user"]) for m in messages if m.get("user")]
    ids += [str(m["channel"].get("name")) for m in messages if (m.get("channel") or {}).get("is_im")]  # a direct message is named by the person's id
    ids += [user for m in messages for user in re.findall(r"<@([UW][A-Z0-9]+)", str(m.get("text")))]
    names = await _people(slack, ids)
    lines = []
    for message in messages:
        channel = message.get("channel") or {}
        where = names.get(str(channel.get("name"))) or f"#{channel.get('name')}" if channel else ""
        who = names.get(str(message.get("user"))) or message.get("username") or message.get("user") or "an app"
        when = f"{datetime.fromtimestamp(float(message.get('ts') or 0), UTC):%a %Y-%m-%d %H:%M}"
        about = [when, *([f"in {where} (id {channel.get('id')})"] if where else []), str(who), f"thread {_thread_of(message)}"]
        if message.get("reply_count"):
            about.append(f"{message['reply_count']} replies")
        lines.append(f"- {' | '.join(about)}\n  " + readable(str(message.get("text") or "(no text)"), names).replace("\n", "\n  "))
    return lines


async def _search(slack: Slack, args: SearchMessages, key: uuid.UUID) -> str:
    asked = {"query": args.query, "count": args.max_results or 10, "sort": "timestamp", "sort_dir": "desc"}
    found = (await slack.read("/search.messages", params=asked)).get("messages") or {}
    matches = found.get("matches") or []
    if not matches:
        return "No message matches."
    return "\n".join([f"{found.get('total') or len(matches)} match, the newest {len(matches)} (times are UTC):", *await _messages(slack, matches)])


async def _conversation(slack: Slack, conversation_id: str) -> str:
    """Its name, as it is listed."""
    found = (await slack.read("/conversations.info", params={"channel": conversation_id})).get("channel") or {}
    return _name(found, await _people(slack, [str(found["user"])]) if found.get("is_im") and found.get("user") else {})


async def _read(slack: Slack, args: ReadChannel, key: uuid.UUID) -> str:
    name = await _conversation(slack, args.channel_id)
    try:
        found = await slack.read("/conversations.history", params={"channel": args.channel_id, "limit": args.max_messages or 15})
    except SlackRefusedError as refused:
        if refused.error != "not_in_channel":
            raise
        return f"The bot is not in {name}, so it cannot read it. Someone in that channel can invite it in Slack."
    messages = found.get("messages") or []
    if not messages:
        return f"{name} has no messages."
    more = ["There are older messages than these."] if found.get("has_more") else []
    return "\n".join([f"{name}, newest first (times are UTC; replies inside threads are not shown):", *await _messages(slack, messages), *more])


async def _is_there(slack: Slack, channel_id: str, ts: str) -> bool:
    """Slack takes a reply to a message that does not exist and posts it to the whole channel, with no error (seen live). Asking for a link needs no scope."""
    try:
        await slack.read("/chat.getPermalink", params={"channel": channel_id, "message_ts": ts})
    except SlackRefusedError as refused:
        if refused.error != "message_not_found":
            raise
        return False
    return True


async def _send(slack: Slack, args: SendMessage, key: uuid.UUID) -> str:
    name = await _conversation(slack, args.channel_id)
    if not same_words(args.channel_name.lstrip("#"), name.lstrip("#")):
        return another("conversation", args.channel_name, name)
    if args.thread_ts and not await _is_there(slack, args.channel_id, args.thread_ts):
        return f"Nothing was sent to {name}: the message to reply to is not there. Find it again, or ask the person whether to send a new message instead."
    # No preview: Slack would fetch a link's page and add what it says to a message nobody approved with it.
    message = {"channel": args.channel_id, "text": escape(args.text), "unfurl_links": False, "unfurl_media": False}
    try:
        await slack.write("POST", "/chat.postMessage", json=message | ({"thread_ts": args.thread_ts} if args.thread_ts else {}))
    except SlackRefusedError as refused:
        why = next((words for error, words in _WHY_NOT.items() if refused.error.startswith(error)), None)
        if why is None:
            raise
        return f"Nothing was sent to {name}: {why}."
    return f"Sent to {name}" + (", in the thread." if args.thread_ts else ".")


RUNNERS: dict[str, ToolRunner] = {
    "SLACK_SEARCH_MESSAGES": runner(Slack, BASE, _search),
    "SLACK_LIST_CHANNELS": runner(Slack, BASE, _channels),
    "SLACK_SEND_MESSAGE": runner(Slack, BASE, _send),
    "SLACKBOT_LIST_CHANNELS": runner(Slack, BASE, _bot_channels),
    "SLACKBOT_READ_CHANNEL": runner(Slack, BASE, _read),
    "SLACKBOT_POST_MESSAGE": runner(Slack, BASE, _send),
}
