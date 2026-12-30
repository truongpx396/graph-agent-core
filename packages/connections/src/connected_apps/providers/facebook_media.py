"""A post with pictures, or with a video, from Google Drive (`catalog/facebook.py`). Read 2026-12-29 and 30 on developers.facebook.com, Graph API v27.0.

The files go up first, where nobody sees them, and one last call publishes the post. So whatever fails before that call, nothing was posted: Facebook
deletes a picture left unpublished after about a day, and an upload that is never finished is no video. Two accounts are in one call, the Page's and the
Drive's, and neither one's failure is told as the other's (`SourceError`).
"""
import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any, TypeVar
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel

from connected_apps.catalog.facebook import DriveFile, PublishPhotos, PublishVideo
from connected_apps.providers import oauth
from connected_apps.providers.api import another, same_words
from connected_apps.providers.facebook import BASE, Facebook, FacebookRefusedError
from connected_apps.providers.google import drive as googledrive
from connected_apps.providers.google.api import Google
from connected_apps.providers.google.files import DRIVE
from connected_apps.providers.types import (
    CarryingRunner,
    OutcomeUnknownError,
    SourceError,
)

VIDEO_BASE = BASE.replace("//graph.", "//graph-video.")
_PICTURES = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/bmp": "bmp", "image/x-ms-bmp": "bmp", "image/tiff": "tiff"}
_VIDEOS = {"video/mp4": "mp4", "video/quicktime": "mov"}
_MOST_PICTURE = 4_000_000  # Facebook's own limit
_MOST_VIDEO = 30_000_000  # ours: about 1.2 MB a second went up live (2026-12-30), so about 40 MB is what fits in the time below
_PART = 8_000_000  # of a video in memory at once, however much Facebook asks for
_AT_ONCE = 3  # so ten pictures neither take ten times as long as one nor all sit in memory together
_CARRYING_SECONDS = 35.0  # of the 45 the host waits: running out here is "nothing was posted", and running out there "it may have been"
_In = TypeVar("_In")
_Out = TypeVar("_Out")


async def _each(work: Callable[[_In], Awaitable[_Out]], things: Sequence[_In]) -> list[_Out]:
    """The answers in order. The first failure stops the rest: `gather` alone would leave them running after the call has answered."""
    gate = asyncio.Semaphore(_AT_ONCE)

    async def one(thing: _In) -> _Out:
        async with gate:
            return await work(thing)

    tasks = [asyncio.create_task(one(thing)) for thing in things]
    try:
        return list(await asyncio.gather(*tasks))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _look(drive: Google, wanted: DriveFile, kinds: Mapping[str, str], takes: str, at_most: int) -> tuple[dict[str, Any], str | None]:
    """What the file is, and what stops it from being posted."""
    try:
        found = await googledrive.describe(drive, wanted.file_id)
    except oauth.ProviderError as failed:
        if failed.status == 404:
            return {}, f"Nothing was posted: the connected Google Drive has no {wanted.name!r} with that id, or cannot see it."
        raise
    name = str(found.get("name") or "")
    if not same_words(wanted.name, name):
        return found, another("file", wanted.name, name)
    if found.get("mimeType") not in kinds:
        return found, f"Nothing was posted: {name!r} is {googledrive.type_of(found)}. This takes {takes}."
    if int(found.get("size") or 0) > at_most:
        return found, f"Nothing was posted: {_too_big(name, at_most)}. The person can save a smaller copy in Google Drive."
    return found, None


def _too_big(name: str, at_most: int) -> str:
    return f"{name!r} is larger than {at_most // 1_000_000} MB, the most this takes"


async def _unseen(facebook: Facebook, path: str, fields: Mapping[str, str], files: Mapping[str, tuple[str, bytes, str]] | None = None) -> dict[str, Any]:
    """A call that shows nobody anything. One whose answer was lost is a failure like any other: "it may have been posted" would send the person to look
    for nothing."""
    form = httpx.Request("POST", BASE, data=dict(fields), files=files)  # httpx writes the form
    try:
        return await facebook.write("POST", path, content=form.read(), content_type=form.headers["Content-Type"])
    except (OutcomeUnknownError, httpx.HTTPError):
        raise oauth.ProviderError("facebook", "unavailable") from None


async def _picture(drive: Google, facebook: Facebook, wanted: DriveFile, mime: str) -> str:
    """Facebook's id of the picture. It goes up without its own name, which is nobody's business but the person's."""
    picture, cut = await googledrive.content(drive, wanted.file_id, _MOST_PICTURE)
    if cut:  # it grew since it was looked at
        raise FacebookRefusedError(_too_big(wanted.name, _MOST_PICTURE), 400)
    made = await _unseen(facebook, "/me/photos", {"published": "false"}, {"source": (f"picture.{_PICTURES[mime]}", picture, mime)})
    if not made.get("id"):
        raise oauth.ProviderError("facebook", "unavailable")
    return str(made["id"])


async def _photos(source: str, credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
    assert isinstance(args, PublishPhotos)
    drive, facebook = Google(DRIVE, source, transport, timeout), Facebook(BASE, credential, transport, timeout)
    try:
        async with asyncio.timeout(_CARRYING_SECONDS):
            looked = await _each(lambda one: _look(drive, one, _PICTURES, "JPEG, PNG, GIF, BMP and TIFF pictures", _MOST_PICTURE), args.pictures)
            if problems := [problem for _, problem in looked if problem]:
                return "\n".join(problems)
            ids = await _each(lambda one: _picture(drive, facebook, *one), [(one, str(found["mimeType"])) for one, (found, _) in zip(args.pictures, looked, strict=True)])
    except TimeoutError:
        return "Nothing was posted: carrying the pictures took too long. Fewer or smaller ones may work."
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    # A form, as Facebook documents it for several pictures, each one's value being JSON.
    form = {"message": args.message} | {f"attached_media[{at}]": json.dumps({"media_fbid": one}) for at, one in enumerate(ids)}
    try:
        made = (await facebook.write("POST", "/me/feed", content=urlencode(form).encode(), content_type="application/x-www-form-urlencoded")).get("id")
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    if not made:
        raise OutcomeUnknownError("facebook did not say what was made")
    return f"Posted with {len(ids)} picture{'s' if len(ids) > 1 else ''}: https://www.facebook.com/{made}"


class _Parts:
    """A file read from its start to its end, in the lengths asked for."""

    def __init__(self, pieces: AsyncIterator[bytes]) -> None:
        self._pieces, self._held = pieces, bytearray()

    async def take(self, length: int) -> bytes:
        """That many bytes, or fewer when the file ends first."""
        while len(self._held) < length and (piece := await anext(self._pieces, None)) is not None:
            self._held += piece
        part = bytes(self._held[:length])
        del self._held[:length]
        return part


async def _carry_video(parts: _Parts, facebook: Facebook, wanted: DriveFile, mime: str, size: int) -> tuple[str, str]:
    """The upload's session and the video's id. Facebook says which bytes it wants next, about 1 MB at a time, and is sent those."""
    now = await _unseen(facebook, "/me/videos", {"upload_phase": "start", "file_size": str(size)})
    session, video, sent = str(now.get("upload_session_id") or ""), str(now.get("video_id") or ""), 0
    changed = FacebookRefusedError(f"{wanted.name!r} changed in Google Drive while it was read", 400)
    while session and video:
        try:
            start, end = int(now["start_offset"]), int(now["end_offset"])
        except (KeyError, TypeError, ValueError):
            break
        if start != sent:  # what was sent did not arrive, and is not held any more
            break
        if sent == size:
            if await parts.take(1):
                raise changed
            return session, video
        length = min(end - start, _PART, size - start)
        if length <= 0:
            break
        part = await parts.take(length)
        if len(part) != length:
            raise changed
        now = await _unseen(facebook, "/me/videos", {"upload_phase": "transfer", "upload_session_id": session, "start_offset": str(start)},
                            {"video_file_chunk": (f"video.{_VIDEOS[mime]}", part, "application/octet-stream")})
        sent += length
    raise oauth.ProviderError("facebook", "unavailable")


async def _video(source: str, credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
    assert isinstance(args, PublishVideo)
    drive, facebook = Google(DRIVE, source, transport, timeout), Facebook(VIDEO_BASE, credential, transport, timeout)
    try:
        async with asyncio.timeout(_CARRYING_SECONDS):
            found, problem = await _look(drive, args.video, _VIDEOS, "MP4 and MOV videos", _MOST_VIDEO)
            size = int(found.get("size") or 0)
            if problem or not size:
                return problem or f"Nothing was posted: {args.video.name!r} is empty."
            async with facebook.connected() as connected, googledrive.content_stream(drive, args.video.file_id) as pieces:
                session, video = await _carry_video(_Parts(pieces), connected, args.video, str(found["mimeType"]), size)
    except TimeoutError:
        return "Nothing was posted: carrying the video took too long. A smaller copy may work."
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    form = {"upload_phase": "finish", "upload_session_id": session, "description": args.message}
    try:
        done = await facebook.write("POST", "/me/videos", content=urlencode(form).encode(), content_type="application/x-www-form-urlencoded")
    except FacebookRefusedError as refused:
        return f"Nothing was posted: {refused.why}."
    if done.get("success") is not True:
        raise OutcomeUnknownError("facebook did not say the video was published")
    return f"Posted the video: https://www.facebook.com/{video} (Facebook prepares a video first, so it may take a few minutes to show)."


def _told_apart(work: CarryingRunner) -> CarryingRunner:
    """Drive's failure is Drive's: the account to connect again is that one, not the Page's."""
    async def run(source: str, credential: str, args: BaseModel, transport: httpx.AsyncBaseTransport | None, timeout: float, key: uuid.UUID) -> str:
        try:
            return await work(source, credential, args, transport, timeout, key)
        except oauth.ProviderError as failed:
            if failed.provider == Google.provider:
                raise SourceError(failed) from None
            raise

    return run


RUNNERS: dict[str, CarryingRunner] = {"FB_PUBLISH_PAGE_PHOTOS": _told_apart(_photos), "FB_PUBLISH_PAGE_VIDEO": _told_apart(_video)}
