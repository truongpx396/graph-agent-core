"""The `MailSource` adapter (`app/ports/outbound/mail.py`) for Gmail: a read-only client of the Gmail API (specs/033; research.md section 1).

Read from Google's own reference (2026-12-07), because the rest of this module rests on it:
- New mail: `users.history.list` with `startHistoryId`, `historyTypes=messageAdded` and `labelId=INBOX`. The next cursor is the response's `historyId` once there is no `nextPageToken`.
- A `startHistoryId` that is invalid or out of range answers **404**: the documented signal to run a full sync. It is "typically valid for at least a week, but in some rare
  circumstances may be valid for only a few hours", so the cursor is perishable: on a 404 this lists the messages received after `since` (`messages.list`, `q=after:<epoch> in:inbox`)
  and says it did (`resynced`). With no cursor at all it does the same, and takes the current `historyId` from `users.getProfile` BEFORE listing, so nothing that arrives during the
  listing is missed (the overlap is the store's unique key's to absorb).
- A message: `users.messages.get` with `format=full` (`mime.py` reads it). An attachment's content is never requested.
- Replies: `users.messages.list` with `q=in:sent after:<epoch>`; each listed message carries its `threadId`, so one paginated list says which threads the mailbox answered in
  (the Sent folder, read like the inbox: still `gmail.readonly`).
- The token: the OAuth refresh grant at `oauth2.googleapis.com/token`. The scope the refresh token was granted is `gmail.readonly`, so the provider refuses a write even if a bug asked for one.

NOT measured (no account was available), so not claimed: what the API returns for a mailbox with no INBOX history record, the real text of `Authentication-Results`, and Gmail's quota
behaviour under a large first listing. Failures are mapped by status class; the provider's body never reaches a message or a log (a status and a class only).

Failure policy (Principle V): every call has a timeout, nothing is retried (a cron job's next pass is the retry, and a read is idempotent), and any failure is a `MailSourceError`
whose text is written for the operator and carries no credential. No credential configured is `MailNotConfiguredError`, with no request made.
"""
import logging
import re
import time
from datetime import datetime
from typing import Any

import httpx

from app.adapters.outbound.gmail.mime import parse_message
from app.core.config import settings
from app.ports.outbound.mail import (
    MailIds,
    MailMessage,
    MailNotConfiguredError,
    MailSourceError,
)

logger = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
_PAGE = 500
_PAGE_CAP = 20  # 10,000 ids in one pass; past it the cursor stops at the last record read and the next pass goes on from there
_TOKEN_MARGIN_SECONDS = 60.0
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class GmailMailSource:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport  # a test's recorded server; production uses the real network
        self._token: str | None = None
        self._expires_at = 0.0

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_TIMEOUT, transport=self._transport, follow_redirects=False)

    async def _access_token(self, http: httpx.AsyncClient) -> str:
        if self._token is not None and time.monotonic() < self._expires_at - _TOKEN_MARGIN_SECONDS:
            return self._token
        client_id, client_secret, refresh = settings.gmail_client_id, settings.gmail_client_secret, settings.gmail_refresh_token
        if not (client_id and client_secret and refresh):
            raise MailNotConfiguredError("Gmail is not configured: set GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET and GMAIL_REFRESH_TOKEN.")
        try:
            reply = await http.post(
                TOKEN_URL, data={"grant_type": "refresh_token", "client_id": client_id, "client_secret": client_secret, "refresh_token": refresh}
            )
        except httpx.HTTPError as exc:
            raise MailSourceError(f"Gmail's sign-in service could not be reached ({type(exc).__name__}).") from exc
        if reply.status_code != 200:
            logger.warning("gmail_token_refused", extra={"status": reply.status_code})
            raise MailSourceError(f"Gmail refused the credentials (status {reply.status_code}): the refresh token may be revoked or expired.")
        try:
            body = reply.json()
            token = body["access_token"]
            lifetime = float(body.get("expires_in", 3600))
        except (ValueError, KeyError, TypeError) as exc:
            raise MailSourceError("Gmail's sign-in service answered with something unreadable.") from exc
        self._token, self._expires_at = str(token), time.monotonic() + lifetime
        return self._token

    async def _get(self, http: httpx.AsyncClient, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        token = await self._access_token(http)
        try:
            return await http.get(f"{API}{path}", params=params, headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            raise MailSourceError(f"Gmail could not be reached ({type(exc).__name__}).") from exc

    @staticmethod
    def _json(reply: httpx.Response, what: str) -> dict[str, Any]:
        if reply.status_code != 200:
            logger.warning("gmail_request_failed", extra={"what": what, "status": reply.status_code})
            raise MailSourceError(f"Gmail refused {what} (status {reply.status_code}).")
        try:
            body = reply.json()
        except ValueError as exc:
            raise MailSourceError(f"Gmail answered {what} with something unreadable.") from exc
        if not isinstance(body, dict):
            raise MailSourceError(f"Gmail answered {what} with something unreadable.")
        return body

    async def list_new(self, cursor: str | None, *, since: datetime) -> MailIds:
        async with self._client() as http:
            if cursor is not None:
                found = await self._from_history(http, cursor)
                if found is not None:
                    return found
            return await self._from_window(http, since, resynced=cursor is not None)

    async def _from_history(self, http: httpx.AsyncClient, cursor: str) -> MailIds | None:
        """None when Gmail no longer has the cursor (404): the caller scans a time window instead."""
        ids: list[str] = []
        seen: set[str] = set()
        next_cursor = cursor
        page_token: str | None = None
        for _ in range(_PAGE_CAP):
            params: dict[str, Any] = {"startHistoryId": cursor, "historyTypes": "messageAdded", "labelId": "INBOX", "maxResults": _PAGE}
            if page_token:
                params["pageToken"] = page_token
            reply = await self._get(http, "/history", params)
            if reply.status_code == 404:
                return None
            body = self._json(reply, "the history list")
            for record in body.get("history") or []:
                for added in record.get("messagesAdded") or []:
                    message_id = str((added.get("message") or {}).get("id") or "")
                    if message_id and message_id not in seen:
                        seen.add(message_id)
                        ids.append(message_id)
                next_cursor = str(record.get("id") or next_cursor)
            page_token = body.get("nextPageToken")
            if not page_token:
                return MailIds(ids=tuple(ids), cursor=str(body.get("historyId") or next_cursor))
        return MailIds(ids=tuple(ids), cursor=next_cursor)  # the page cap: go on from the last record read next time

    async def _from_window(self, http: httpx.AsyncClient, since: datetime, *, resynced: bool) -> MailIds:
        # The mailbox's current history id FIRST: anything that arrives while the list is read is then after the cursor.
        profile = self._json(await self._get(http, "/profile"), "the profile")
        cursor = str(profile.get("historyId") or "")
        if not cursor:
            raise MailSourceError("Gmail's profile named no history id.")
        ids: list[str] = []
        page_token: str | None = None
        for _ in range(_PAGE_CAP):
            params: dict[str, Any] = {"q": f"in:inbox after:{int(since.timestamp())}", "maxResults": _PAGE}
            if page_token:
                params["pageToken"] = page_token
            body = self._json(await self._get(http, "/messages", params), "the message list")
            ids.extend(str(m.get("id")) for m in body.get("messages") or [] if m.get("id"))
            page_token = body.get("nextPageToken")
            if not page_token:
                break
        ids.reverse()  # Gmail lists newest first; the port says oldest first
        return MailIds(ids=tuple(ids), cursor=cursor, resynced=resynced)

    async def get(self, message_id: str) -> MailMessage | None:
        if not _ID.fullmatch(message_id):  # it is put into a path: only what a Gmail id looks like goes there
            return None
        async with self._client() as http:
            reply = await self._get(http, f"/messages/{message_id}", {"format": "full"})
            if reply.status_code == 404:
                return None
            return parse_message(self._json(reply, "a message"))

    async def sent_thread_ids(self, *, since: datetime) -> frozenset[str]:
        threads: set[str] = set()
        async with self._client() as http:
            page_token: str | None = None
            for _ in range(_PAGE_CAP):
                params: dict[str, Any] = {"q": f"in:sent after:{int(since.timestamp())}", "maxResults": _PAGE}
                if page_token:
                    params["pageToken"] = page_token
                body = self._json(await self._get(http, "/messages", params), "the sent list")
                threads.update(str(m["threadId"]) for m in body.get("messages") or [] if _ID.fullmatch(str(m.get("threadId") or "")))
                page_token = body.get("nextPageToken")
                if not page_token:
                    break
        return frozenset(threads)
