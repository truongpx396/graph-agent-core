"""X: who connected, and what runs the tools (`catalog/x.py`). Read 2026-12-28 on docs.x.com. Over its API, not its MCP server: research.md R13.

Every call is paid for by the deployment's own X account, a read by the post it returns, so nothing is fetched that is not shown.
"""
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from connected_apps.catalog.x import CreatePost, ListPosts, ReplyToPost
from connected_apps.providers import oauth
from connected_apps.providers.api import Api, another, runner, same_words
from connected_apps.providers.types import AccountInfo, OutcomeUnknownError, ToolRunner

BASE = "https://api.x.com/2"
_FIELDS = {"post.fields": "created_at,note_post,public_metrics", "expansions": "author_id", "user.fields": "username"}
_NO_CREDIT = "the X account this deployment pays with has no credit left. Its operator can add some at console.x.com"
_NOT_ALLOWED = "X did not let this app do that"
_NO_REPLY = ("X lets an app reply only to a post whose author mentioned this account or quoted one of its posts. The person can reply to this one in X itself")


class XRefusedError(oauth.ProviderError):
    """`why` is for the person, in our words, from the kind of problem X names."""

    def __init__(self, why: str, status: int, kind: str = "") -> None:
        self.why, self.kind = why, kind
        super().__init__("x", "refused", status)


class X(Api):
    provider = "x"

    def _check(self, response: httpx.Response, *, write: bool) -> None:
        status = response.status_code
        if status == 409 and write:  # the first delivery of this very call is still being worked on
            raise OutcomeUnknownError("x is still working on this post")
        if status in (402, 403):
            try:
                problem = response.json()
            except ValueError:
                problem = None
            problem = problem if isinstance(problem, dict) else {}
            kind, said = str(problem.get("type")).rpartition("/")[2], str(problem.get("detail")).lower()
            if status == 402:
                raise XRefusedError(_NO_CREDIT, status, kind)
            # Not documented, and only X's gist is read: the same text twice in a row is refused.
            raise XRefusedError("this account has already posted the same text" if "duplicate" in said else _NOT_ALLOWED, status, kind)
        super()._check(response, write=write)


async def _me(x: X) -> dict[str, Any]:
    found = (await x.read("/users/me")).get("data") or {}
    if not found.get("id") or not found.get("username"):
        raise oauth.ProviderError("x", "unavailable")
    return dict(found)


async def identify(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> AccountInfo:
    access, renewal, lasts = tokens.get("access_token"), tokens.get("refresh_token"), tokens.get("expires_in")
    if not access or not renewal:  # with no `offline.access` it would stop working in two hours
        raise oauth.ProviderError("x", "refused")
    me = await _me(X(BASE, str(access), transport, timeout))
    return AccountInfo(
        provider_account_id=str(me["id"]), display_name=f"@{me['username']}", granted_scopes=tuple(str(tokens.get("scope") or "").split()),
        secret=str(renewal), access_token=str(access),
        access_expires_at=datetime.now(UTC) + timedelta(seconds=int(lasts)) if isinstance(lasts, int | float) else None,
    )


def _authors(body: Mapping[str, Any]) -> dict[str, str]:
    return {str(user.get("id")): f"@{user.get('username')}" for user in (body.get("includes") or {}).get("users") or []}


def _lines(body: Mapping[str, Any]) -> list[str]:
    authors, lines = _authors(body), []
    for post in body.get("data") or []:
        numbers = post.get("public_metrics") or {}
        did = ", ".join(f"{numbers[key]} {words}" for key, words in (("like_count", "likes"), ("reply_count", "replies"), ("repost_count", "reposts")) if numbers.get(key))
        when = str(post.get("created_at") or "")[:16].replace("T", " ")
        said = str((post.get("note_post") or {}).get("text") or post.get("text") or "(no text)")  # `text` is cut for a long post
        about = " | ".join(part for part in (f"id {post.get('id')}", when, authors.get(str(post.get("author_id")), "someone"), did) if part)
        lines.append(f"- {about}\n  " + said.replace("\n", "\n  "))
    return lines


async def _list(x: X, args: ListPosts, what: str, head: str, none: str, **params: str) -> str:
    try:
        me = await _me(x)
        body = await x.read(f"/users/{me['id']}/{what}", params={"max_results": args.max_results or 10, **_FIELDS, **params})
    except XRefusedError as refused:
        return f"Nothing was read: {refused.why}."
    lines = _lines(body)
    return "\n".join([f"{head} @{me['username']}, newest first (times are UTC):", *lines]) if lines else none


async def _mine(x: X, args: ListPosts, key: uuid.UUID) -> str:
    return await _list(x, args, "tweets", "Posts by", "No posts yet.", exclude="retweets")


async def _mentions(x: X, args: ListPosts, key: uuid.UUID) -> str:
    return await _list(x, args, "mentions", "Posts that mention", "Nobody has mentioned this account lately.")


async def _publish(x: X, key: uuid.UUID, body: dict[str, Any]) -> str:
    # The key replays the first answer for a day, where X has turned that on for the app. It does not say whether it has, so the host's own guard is what counts.
    made = (await x.write("POST", "/tweets", json=body, headers={"Idempotency-Key": str(key)})).get("data") or {}
    if not made.get("id"):
        raise OutcomeUnknownError("x did not say which post was made")
    return str(made["id"])


async def _create(x: X, args: CreatePost, key: uuid.UUID) -> str:
    try:
        made = await _publish(x, key, {"text": args.text})
    except XRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    return f"Posted: https://x.com/i/status/{made}"


async def _reply(x: X, args: ReplyToPost, key: uuid.UUID) -> str:
    try:
        found = await x.read(f"/tweets/{args.post_id}", params=_FIELDS)
        if not found.get("data"):  # X answers 200 with `errors` for one that is gone or hidden
            return "Nothing was posted: there is no post with that id, or this account cannot see it."
        author = _authors(found).get(str(found["data"].get("author_id")), "")
        if not same_words(args.author.lstrip("@"), author.lstrip("@")):
            return another("author of the post", args.author, author)
        made = await _publish(x, key, {"text": args.text, "reply": {"in_reply_to_tweet_id": args.post_id}})
    except XRefusedError as refused:
        return f"Nothing was posted: {_NO_REPLY if refused.kind == 'not-authorized-for-resource' else refused.why}."
    return f"Replied to {author}: https://x.com/i/status/{made}"


RUNNERS: dict[str, ToolRunner] = {
    "X_GET_MY_POSTS": runner(X, BASE, _mine),
    "X_GET_MENTIONS": runner(X, BASE, _mentions),
    "X_CREATE_POST": runner(X, BASE, _create),
    "X_REPLY_TO_POST": runner(X, BASE, _reply),
}
