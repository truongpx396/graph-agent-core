"""A Facebook Page: five tools (specs/038 data-model.md). What runs them is `providers/facebook.py`, and `providers/facebook_media.py`
for pictures and a video.

A Page and not a person: Facebook lets no app post to a personal profile. The person picks the Page when they connect.
"""
import re
from collections.abc import Mapping
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, StringConstraints, field_validator

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.googlefiles import DRIVE_READONLY, FileId, in_link
from connected_apps.catalog.types import (
    AppDefinition,
    OAuth2Method,
    Source,
    ToolDefinition,
)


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


class DriveFile(Args):
    file_id: FileId = Field(description="Its id in Google Drive as listed")
    name: str = Field(min_length=1, max_length=300, description="Its name as listed: the person approving sees it, and it is checked")


class PublishPhotos(Args):
    message: Prose = Field(min_length=1, max_length=10_000)
    pictures: list[DriveFile] = Field(min_length=1, max_length=10, description="In the order to show them: numbered names in number order, unless the person says another")

    @field_validator("pictures")
    @classmethod
    def _each_once(cls, value: list[DriveFile]) -> list[DriveFile]:
        if len({one.file_id for one in value}) != len(value):
            raise ValueError("the same picture is listed twice")
        return value


class PublishVideo(Args):
    message: Prose = Field(min_length=1, max_length=10_000)
    video: DriveFile


_NAME_SHOWN, _IN_A_ROW = 100, 4  # the host cuts a card's row at 800 characters: four of these fit, ten do not


def _files(given: object) -> list[tuple[str, str]]:
    """Each file's name, and a link that opens it: a name alone does not show the person what everyone is about to see."""
    found: list[tuple[str, str]] = []
    for one in given if isinstance(given, list | tuple) else (given,):
        if isinstance(one, Mapping):
            name, file_id = text(one, "name"), in_link(text(one, "file_id"))
            found.append((name if len(name) <= _NAME_SHOWN else name[:_NAME_SHOWN - 1] + "\u2026", f"https://drive.google.com/open?id={file_id}"))
    return found


def _picture_rows(args: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    """In several rows, so that none of ten is cut off a card somebody approves."""
    shown = _files(args.get("pictures"))
    parts = [shown[at:at + _IN_A_ROW] for at in range(0, len(shown), _IN_A_ROW)]
    return tuple(("Pictures" if at == 0 else "More pictures", "\n".join(f"{name} ({link})" for name, link in part)) for at, part in enumerate(parts))


def _names(given: object) -> str:
    return ", ".join(name for name, _ in _files(given))


class ReplyToComment(Args):
    comment_id: CommentId = Field(description="The comment's id as listed")
    comment: str = Field(min_length=1, max_length=300, description="How that comment begins, word for word as listed: the person approving sees it, and it is checked")
    message: Prose = Field(min_length=1, max_length=8_000)


READS = frozenset({"pages_show_list", "pages_read_engagement", "pages_read_user_content"})
POSTS = frozenset({"pages_show_list", "pages_read_engagement", "pages_manage_posts"})
REPLIES = READS | {"pages_manage_engagement"}

FACEBOOK = AppDefinition(
    id="facebook", name="Facebook Page", category="Social", logo="facebook.svg", tool_prefix="FB_",
    description="See the posts and comments of a Page you manage, and post, with pictures or a video from your Google Drive too, or answer as the Page once you approve. Not your personal profile.",
    method=OAuth2Method(provider="facebook", scopes=tuple(sorted(READS | POSTS | REPLIES))), scopes_allowed=frozenset({"personal", "team"}),
    tools=(
        ToolDefinition(
            "FB_LIST_PAGE_POSTS", "List the Page's posts", "List the latest posts on the connected Facebook Page, each with its newest comments and their ids.",
            "read_only", ListPosts, READS,
        ),
        ToolDefinition(
            "FB_PUBLISH_PAGE_POST", "Post", "Publish a post of words, or words and a link, on the connected Facebook Page, as the Page. Everyone can see it. "
            "It carries no picture or video: for those, use fb_publish_page_photos or fb_publish_page_video.", "outward", PublishPost, POSTS,
            idempotency="first_layer_only", rows=lambda args: rows(("Post", prose(args, "message")), ("Link", text(args, "link"))),
            describe=lambda args, account: f"Post on the Page {account}: {prose(args, 'message')} {text(args, 'link')}".rstrip(),
        ),
        ToolDefinition(
            "FB_PUBLISH_PAGE_PHOTOS", "Post pictures",
            "Publish one post with 1 to 10 pictures from the connected Google Drive on the connected Facebook Page, as the Page. Everyone can see it. "
            "JPEG, PNG, GIF, BMP or TIFF, each up to 4 MB.", "outward", PublishPhotos, POSTS,
            idempotency="first_layer_only", rows=lambda args: rows(("Post", prose(args, "message")), *_picture_rows(args)),
            describe=lambda args, account: f"Post on the Page {account} with the pictures {_names(args.get('pictures'))}: {prose(args, 'message')}",
            source=Source("googledrive", frozenset({DRIVE_READONLY})), timeout_seconds=45,
        ),
        ToolDefinition(
            "FB_PUBLISH_PAGE_VIDEO", "Post a video",
            "Publish one post with a video from the connected Google Drive on the connected Facebook Page, as the Page. Everyone can see it. "
            "An MP4 or MOV file that is already made, up to 30 MB.", "outward", PublishVideo, POSTS,
            idempotency="first_layer_only",
            rows=lambda args: rows(("Post", prose(args, "message")), ("Video", "".join(f"{name} ({link})" for name, link in _files(args.get("video"))))),
            describe=lambda args, account: f"Post on the Page {account} with the video {_names(args.get('video'))}: {prose(args, 'message')}",
            source=Source("googledrive", frozenset({DRIVE_READONLY})), timeout_seconds=45,
        ),
        ToolDefinition(
            "FB_REPLY_TO_COMMENT", "Answer a comment", "Answer a comment on the connected Facebook Page, as the Page. Everyone can see it.", "outward",
            ReplyToComment, REPLIES, idempotency="first_layer_only",
            rows=lambda args: rows(("Their comment", text(args, "comment")), ("Comment id", text(args, "comment_id")), ("Answer", prose(args, "message"))),
            describe=lambda args, account: f"Answer '{text(args, 'comment')}' ({text(args, 'comment_id')}) as the Page {account}: {prose(args, 'message')}",
        ),
    ),
)
