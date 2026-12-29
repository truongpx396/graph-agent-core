"""A Facebook Page: three tools (specs/038 data-model.md). What runs them is `providers/facebook.py`.

A Page and not a person: Facebook lets no app post to a personal profile. The person picks the Page when they connect.
"""
import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, StringConstraints

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition


def _https(value: str) -> str:
    """A public web address, and one that reads as where it goes: `https://bank.example@evil.example` opens evil.example."""
    parts = urlsplit(value)
    if parts.scheme != "https" or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", parts.netloc) or re.search(r"\s", value):
        raise ValueError("must be one https:// address")
    return value


Link = Annotated[str, StringConstraints(max_length=2_000, strip_whitespace=True), AfterValidator(_https)]
CommentId = Annotated[str, StringConstraints(max_length=100, pattern=r"^[0-9]+(_[0-9]+)*$")]


class ListPosts(Args):
    max_results: int | None = Field(ge=1, le=50, description="Null for 10")


class PublishPost(Args):
    message: Prose = Field(min_length=1, max_length=10_000)
    link: Link | None = Field(description="An https:// address to show under the post. Null for none")


class ReplyToComment(Args):
    comment_id: CommentId = Field(description="The comment's id as listed")
    comment: str = Field(min_length=1, max_length=300, description="How that comment begins, word for word as listed: the person approving sees it, and it is checked")
    message: Prose = Field(min_length=1, max_length=8_000)


READS = frozenset({"pages_show_list", "pages_read_engagement", "pages_read_user_content"})
POSTS = frozenset({"pages_show_list", "pages_read_engagement", "pages_manage_posts"})
REPLIES = READS | {"pages_manage_engagement"}

FACEBOOK = AppDefinition(
    id="facebook", name="Facebook Page", category="Social", logo="facebook.svg", tool_prefix="FB_",
    description="See the posts and comments of a Page you manage, and post or answer as the Page once you approve. Not your personal profile.",
    method=OAuth2Method(provider="facebook", scopes=tuple(sorted(READS | POSTS | REPLIES))), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "FB_LIST_PAGE_POSTS", "List the Page's posts", "List the latest posts on the connected Facebook Page, each with its newest comments and their ids.",
            "read_only", ListPosts, READS,
        ),
        ToolDefinition(
            "FB_PUBLISH_PAGE_POST", "Post", "Publish a post on the connected Facebook Page, as the Page. Everyone can see it.", "outward", PublishPost, POSTS,
            idempotency="first_layer_only", rows=lambda args: rows(("Post", prose(args, "message")), ("Link", text(args, "link"))),
            describe=lambda args, account: f"Post on the Page {account}: {prose(args, 'message')} {text(args, 'link')}".rstrip(),
        ),
        ToolDefinition(
            "FB_REPLY_TO_COMMENT", "Answer a comment", "Answer a comment on the connected Facebook Page, as the Page. Everyone can see it.", "outward",
            ReplyToComment, REPLIES, idempotency="first_layer_only",
            rows=lambda args: rows(("Their comment", text(args, "comment")), ("Comment id", text(args, "comment_id")), ("Answer", prose(args, "message"))),
            describe=lambda args, account: f"Answer '{text(args, 'comment')}' ({text(args, 'comment_id')}) as the Page {account}: {prose(args, 'message')}",
        ),
    ),
)
