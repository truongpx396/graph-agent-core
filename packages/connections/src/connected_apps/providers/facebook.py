"""A Facebook Page: which Pages a sign-in gave, and what runs the tools (`catalog/facebook.py`). Read 2026-12-28 on developers.facebook.com, Graph API v27.0.

What is kept is the Page's own token, which acts as the Page and nothing else; the person's is used once, to list their Pages, and dropped.
"""
import uuid
from collections.abc import Mapping
from typing import Any

import httpx

from connected_apps.catalog.facebook import ListPosts, PublishPost, ReplyToComment
from connected_apps.providers import oauth
from connected_apps.providers.api import Api, another, runner
from connected_apps.providers.types import AccountInfo, OutcomeUnknownError, ToolRunner

BASE = f"https://graph.facebook.com/{oauth.GRAPH_VERSION}"
_LISTS = 5  # of 100 Pages
_COMMENTS = 5
# Facebook's error codes (/docs/graph-api/guides/error-handling, /overview/rate-limiting), whatever the HTTP status is.
_TOKEN_GONE, _TEMPORARY = frozenset({102, 190}), frozenset({1, 2})
_TOO_MANY = frozenset({4, 17, 32, 341, 613, 80001})
_NOT_ALLOWED = ("Facebook did not allow it. Whoever connected the Page needs a role on it that may do this, and while the Facebook app is in development "
                "mode also a role on that app")
_WHY = {
    324: "Facebook could not read one of the pictures",
    352: "Facebook does not take this kind of video file",
    382: "Facebook says the video file is too small",
    6000: "Facebook could not use the video file",
    368: "Facebook has blocked this kind of action for the Page for now. Its Page settings say why",
    506: "it is the same text as the post before it, which Facebook does not take twice in a row",
    1609005: "Facebook could not read the page behind that link",
}


class FacebookRefusedError(oauth.ProviderError):
    """`why` is for the person, in our words."""

    def __init__(self, why: str, status: int) -> None:
        self.why = why
        super().__init__("facebook", "refused", status)


class Facebook(Api):
    provider = "facebook"

    def _check(self, response: httpx.Response, *, write: bool) -> None:
        if response.status_code >= 400 and (failed := _failure(response, write=write)):
            raise failed
        super()._check(response, write=write)


def _failure(response: httpx.Response, *, write: bool) -> Exception | None:
    """What Facebook's code says went wrong. None for one that is not known, or no code at all: the HTTP status says the rest."""
    try:
        error = response.json()["error"]
        code, subcode = int(error["code"]), error.get("error_subcode")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if code in _TOKEN_GONE:
        return oauth.ProviderError("facebook", "refused", 401)
    if code in _TOO_MANY:
        return oauth.ProviderError("facebook", "unavailable", 429)
    if code in _TEMPORARY:
        return OutcomeUnknownError("facebook broke on a write") if write else oauth.ProviderError("facebook", "unavailable", response.status_code)
    if code == 100 and subcode == 33:  # no such thing, or not one this Page may see
        return oauth.ProviderError("facebook", "refused", 404)
    why = _NOT_ALLOWED if code in (3, 10) or 200 <= code <= 299 else _WHY.get(code)
    return FacebookRefusedError(why, response.status_code) if why else None


async def identify(tokens: Mapping[str, Any], transport: httpx.AsyncBaseTransport | None, timeout: float) -> tuple[AccountInfo, ...]:
    """The Pages the person shared. An id is `<who signed in>/<the Page>`: withdrawing the access ends every Page of that person's at once."""
    facebook = Facebook(BASE, str(tokens.get("access_token") or ""), transport, timeout)
    person = (await facebook.read("/me", params={"fields": "id"})).get("id")
    if not person:
        raise oauth.ProviderError("facebook", "unavailable")
    # The person may untick any permission, and the answer to the sign-in does not say which.
    asked = (await facebook.read("/me/permissions", params={"limit": 100})).get("data") or []
    granted = tuple(str(one.get("permission")) for one in asked if one.get("status") == "granted")
    found: list[AccountInfo] = []
    after: dict[str, str] = {}
    for _ in range(_LISTS):
        body = await facebook.read("/me/accounts", params={"fields": "id,name,access_token", "limit": 100, **after})
        found += [AccountInfo(f"{person}/{page['id']}", str(page.get("name") or page["id"])[:200], granted, page["access_token"], page["access_token"])
                  for page in body.get("data") or [] if page.get("id") and page.get("access_token")]
        paging = body.get("paging") or {}
        if not paging.get("next"):
            break
        after = {"after": str((paging.get("cursors") or {}).get("after"))}
    return tuple(found)


def _said(post: Mapping[str, Any]) -> str:
    return " ".join(str(post.get("message") or post.get("story") or "(no text)").split())


def _when(post: Mapping[str, Any]) -> str:
    return str(post.get("created_time") or "")[:16].replace("T", " ")


async def _list(facebook: Facebook, args: ListPosts, key: uuid.UUID) -> str:
    fields = f"id,message,story,created_time,is_published,comments.limit({_COMMENTS}).order(reverse_chronological){{id,message,created_time,from}}"
    try:
        body = await facebook.read("/me/feed", params={"fields": fields, "limit": args.max_results or 10})
    except FacebookRefusedError as refused:
        return f"Nothing was read: {refused.why}."
    lines: list[str] = []
    for post in body.get("data") or []:
        lines.append(f"- {_when(post)}{'' if post.get('is_published', True) else ' (not published)'} | https://www.facebook.com/{post.get('id')}\n  {_said(post)}")
        lines += [f"  - comment id {one.get('id')} | {_when(one)} | {(one.get('from') or {}).get('name') or 'someone'}: {_said(one)}"
                  for one in (post.get("comments") or {}).get("data") or []]
    return "\n".join([f"Posts on the Page, newest first, each with up to {_COMMENTS} of its newest comments (times are UTC):", *lines]) if lines else "No posts yet."


async def _write(facebook: Facebook, path: str, body: dict[str, str]) -> str:
    made = (await facebook.write("POST", path, json=body)).get("id")
    if not made:
        raise OutcomeUnknownError("facebook did not say what was made")
    return str(made)


async def _publish(facebook: Facebook, args: PublishPost, key: uuid.UUID) -> str:
    try:
        made = await _write(facebook, "/me/feed", {"message": args.message} | ({"link": args.link} if args.link else {}))
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    return f"Posted: https://www.facebook.com/{made}"


def _begins(given: str, found: str) -> bool:
    """A comment is long, so its first words are enough, but more than one or two of them: `the` begins many."""
    given, found = " ".join(given.rstrip(" .\u2026").split()).casefold(), " ".join(found.split()).casefold()
    return found.startswith(given) and len(given) >= min(15, len(found.rstrip(" .\u2026")))


async def _answer(facebook: Facebook, args: ReplyToComment, key: uuid.UUID) -> str:
    try:
        found = _said(await facebook.read(f"/{args.comment_id}", params={"fields": "message"}))
        if not _begins(args.comment, found):
            return another("comment", args.comment, found[:200])
        await _write(facebook, f"/{args.comment_id}/comments", {"message": args.message})
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    return "Answered, as the Page."


RUNNERS: dict[str, ToolRunner] = {
    "FB_LIST_PAGE_POSTS": runner(Facebook, BASE, _list),
    "FB_PUBLISH_PAGE_POST": runner(Facebook, BASE, _publish),
    "FB_REPLY_TO_COMMENT": runner(Facebook, BASE, _answer),
}
