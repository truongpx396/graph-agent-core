"""X, as the person: four tools (specs/038 data-model.md). What runs them is `providers/x.py`.

A post goes out under the person's own name, so this app is connected for oneself only.
"""
import re
import unicodedata
from typing import Annotated

from pydantic import AfterValidator, Field, StringConstraints

from connected_apps.catalog.fields import Args, Prose, prose, rows, text
from connected_apps.catalog.types import AppDefinition, OAuth2Method, ToolDefinition

LONGEST = 280
# X's own table (github.com/twitter/twitter-text, config/v3.json, read 2026-12-28): these characters count one, any other two, and a link 23.
_ONE = ((0, 4351), (8192, 8205), (8208, 8223), (8242, 8247))
_LINK = re.compile(r"https?://\S*[^\s.,;:!?)\]'\"]", re.IGNORECASE)
# What is drawn as one emoji counts as one: a flag's second letter, and what a joiner, a skin tone or a variation mark adds.
_FLAG = re.compile("([\U0001f1e6-\U0001f1ff])[\U0001f1e6-\U0001f1ff]")
_ADDED = re.compile("[\ufe0f\U0001f3fb-\U0001f3ff]|\u200d.")
_POST = re.compile(r"(?:https?://)?(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:i/web|\w+)/status/(\d{1,19})(?:[/?#].*)?|(\d{1,19})", re.ASCII)


def counted(value: str) -> int:
    """How long X says a post is. A link with no `http` in front is counted by its letters, not as X counts it."""
    rest, links = _LINK.subn("", unicodedata.normalize("NFC", value))
    rest = _ADDED.sub("", _FLAG.sub(r"\1", rest))
    return links * 23 + sum(1 if any(low <= ord(ch) <= high for low, high in _ONE) else 2 for ch in rest)


def _fits(value: str) -> str:
    if (length := counted(value)) > LONGEST:
        raise ValueError(f"X counts {length} characters here and takes {LONGEST} at most. Shorten it")
    return value


def _post_id(value: str) -> str:
    found = _POST.fullmatch(value)
    if not found:
        raise ValueError("must be a post's id as listed, or its link")
    return found[1] or found[2]


# `max_length` is only a bound for the schema: a long link makes a post of 280 longer than that.
PostText = Annotated[Prose, AfterValidator(_fits)]
PostId = Annotated[str, Field(coerce_numbers_to_str=True), StringConstraints(max_length=300, strip_whitespace=True), AfterValidator(_post_id)]
_LENGTH = "At most 280 characters as X counts them: a link is 23, and an emoji and many accented or Asian letters are 2 each"


class ListPosts(Args):
    max_results: int | None = Field(ge=5, le=100, description="Null for 10")


class CreatePost(Args):
    text: PostText = Field(min_length=1, max_length=2_000, description=_LENGTH)


class ReplyToPost(Args):
    post_id: PostId = Field(description="The post's id as listed")
    author: str = Field(max_length=50, description="Who wrote that post, by @name as listed: the person approving sees it, and it is checked")
    text: PostText = Field(min_length=1, max_length=2_000, description=_LENGTH)


READS = frozenset({"tweet.read", "users.read"})
WRITES = READS | {"tweet.write"}

X = AppDefinition(
    id="x", name="X", category="Social", logo="x.svg", tool_prefix="X_",
    description="See your posts and who mentioned you, and post or reply as you once you approve.",
    method=OAuth2Method(provider="x", scopes=(*sorted(WRITES), "offline.access")), scopes_allowed=frozenset({"personal"}),
    tools=(
        ToolDefinition("X_GET_MY_POSTS", "List your posts", "List the person's own latest posts on X, with their ids and how they did.", "read_only", ListPosts, READS),
        ToolDefinition(
            "X_GET_MENTIONS", "List mentions", "List the latest posts on X that mention the person, with their ids and authors.", "read_only", ListPosts, READS,
        ),
        ToolDefinition(
            "X_CREATE_POST", "Post", "Publish a post on X as the person. Everyone can see it.", "outward", CreatePost, WRITES,
            idempotency="first_layer_only", rows=lambda args: rows(("Post", prose(args, "text"))),
            describe=lambda args, account: f"Post on X as {account}: {prose(args, 'text')}",
        ),
        ToolDefinition(
            "X_REPLY_TO_POST", "Reply to a post",
            "Reply on X as the person. X only lets an app reply where the post's author mentioned the person: find it with x_get_mentions.",
            "outward", ReplyToPost, WRITES, idempotency="first_layer_only", rows=lambda args: rows(("To", text(args, "author")), ("Their post", text(args, "post_id")), ("Reply", prose(args, "text"))),
            describe=lambda args, account: f"Reply on X as {account} to the post {text(args, 'post_id')} of {text(args, 'author')}: {prose(args, 'text')}",
        ),
    ),
)
