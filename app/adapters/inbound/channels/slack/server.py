"""The Slack bot's own small HTTP listener (specs/030): what Slack calls (a slash command, a button click) and the pages a browser returns to after a login. None of it
is a route of the chat API and none can sit behind the front door: Slack holds no token and a browser coming back from the login page has none yet, so each is authenticated
by what it carries instead.

- `POST /slack/commands` and `POST /slack/interactivity`: the request must carry Slack's signature for exactly this body, within five minutes (`signature.py`), and
  name this bot's workspace (`SLACK_TEAM_ID`). Slack wants an answer within three seconds, so the handler answers 200 at once and the work (which calls the chat API
  as the person) runs after, replying through the request's own `response_url`. A request that fails either check is refused before a byte of it is read as a command.
- `GET /slack/link/callback` and `POST /slack/link/confirm`: account linking (`link.py`). Pages set no-store, no-referrer and a no-frame policy because the address
  carries a one-time code.

Bound to loopback by default; TLS and the public name are the reverse proxy's (the proxy must route `/slack/` here and must NOT require the front door's token for it).
No docs or OpenAPI routes are served.
"""
import asyncio
import contextlib
import html
import json
import logging
import urllib.parse
from collections.abc import Awaitable, Callable, Iterator
from typing import Any, Protocol

import uvicorn
from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import HTMLResponse

from app.adapters.inbound.channels.slack import signature
from app.adapters.inbound.channels.slack.link import (
    CALLBACK_PATH,
    CONFIRM_PATH,
    LinkFlow,
)
from app.core import metrics
from app.core.config import settings

logger = logging.getLogger(__name__)

COMMANDS_PATH = "/slack/commands"
INTERACTIVITY_PATH = "/slack/interactivity"
_MAX_BODY_BYTES = 500_000
_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
}


class Handler(Protocol):
    """What the listener hands a verified request to (`Bot`)."""

    async def on_command(self, form: dict[str, str]) -> None: ...

    async def on_interaction(self, payload: dict[str, Any]) -> None: ...


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    document = f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>{html.escape(title)}</title>{body}"
    return HTMLResponse(document, status_code=status, headers=_PAGE_HEADERS)


def _refused() -> HTMLResponse:
    return _page("Not linked", "<p>This link did not work. It may have expired or been used already. Go back to Slack and run /agent login again.</p>", 400)


async def _run(kind: str, work: Callable[[], Awaitable[None]]) -> None:
    """The work behind an acknowledged request. It runs after the answer was sent, so a failure has nobody to be raised to: it is counted and logged by class."""
    try:
        await work()
    except Exception as exc:  # noqa: BLE001 - nobody is waiting on this: counted, and the person can ask again
        metrics.channel_slack_request_total.labels(kind=kind, outcome="error").inc()
        logger.warning("slack_request_failed", extra={"kind": kind, "error_class": type(exc).__name__})


async def _verified(request: Request, kind: str) -> bytes | None:
    """The raw body when this request is Slack's and fresh, else None (counted). The body is read as bytes and checked as bytes."""
    body = await request.body()
    if len(body) > _MAX_BODY_BYTES or not signature.verify(
        settings.slack_signing_secret, request.headers.get(signature.TIMESTAMP_HEADER), request.headers.get(signature.SIGNATURE_HEADER), body
    ):
        metrics.channel_slack_request_total.labels(kind=kind, outcome="bad_signature").inc()
        return None
    return body


def _ours(team_id: object) -> bool:
    return isinstance(team_id, str) and team_id == settings.slack_team_id


def build_app(handler: Handler, linker: LinkFlow) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post(COMMANDS_PATH)
    async def slack_command(request: Request, background: BackgroundTasks) -> Response:
        body = await _verified(request, "command")
        if body is None:
            return Response(status_code=401)
        parsed = urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
        form = {key: values[0] for key, values in parsed.items() if values}
        if not form.get("user_id") or not form.get("response_url"):
            metrics.channel_slack_request_total.labels(kind="command", outcome="invalid").inc()
            return Response(status_code=400)
        if not _ours(form.get("team_id")):
            metrics.channel_slack_request_total.labels(kind="command", outcome="wrong_workspace").inc()
            return Response(content=json.dumps({"response_type": "ephemeral", "text": "This app is not set up for your workspace."}), media_type="application/json")
        metrics.channel_slack_request_total.labels(kind="command", outcome="accepted").inc()
        background.add_task(_run, "command", lambda: handler.on_command(form))
        return Response(status_code=200)

    @app.post(INTERACTIVITY_PATH)
    async def slack_interactivity(request: Request, background: BackgroundTasks) -> Response:
        body = await _verified(request, "interaction")
        if body is None:
            return Response(status_code=401)
        try:
            raw = urllib.parse.parse_qs(body.decode("utf-8", "replace")).get("payload", [""])[0]
            payload = json.loads(raw)
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            metrics.channel_slack_request_total.labels(kind="interaction", outcome="invalid").inc()
            return Response(status_code=400)
        team = payload.get("team")
        if not _ours(team.get("id") if isinstance(team, dict) else None):
            metrics.channel_slack_request_total.labels(kind="interaction", outcome="wrong_workspace").inc()
            return Response(status_code=200)  # acknowledged and ignored: there is no person of this bot's workspace to answer
        metrics.channel_slack_request_total.labels(kind="interaction", outcome="accepted").inc()
        background.add_task(_run, "interaction", lambda: handler.on_interaction(payload))
        return Response(status_code=200)

    @app.get(CALLBACK_PATH)
    async def link_callback(request: Request) -> HTMLResponse:
        code, state = request.query_params.get("code", ""), request.query_params.get("state", "")
        if request.query_params.get("error") or not code or not state:
            return _refused()
        ask = await linker.callback(code, state)
        if ask is None:
            return _refused()
        body = (
            "<h1>Connect this account?</h1>"
            # nosemgrep: python.django.security.injection.raw-html-format.raw-html-format -- every interpolated value is html.escape'd; tests/adapters/inbound/channels/slack/test_server.py::TestTheLinkPages::test_the_confirmation_names_both_sides_and_escapes_what_it_shows feeds each a hostile string
            f"<p>Slack user <b>{html.escape(ask.slack)}</b> will be able to approve and reject actions as <b>{html.escape(ask.account)}</b>.</p>"
            "<p>If you did not ask for this in Slack yourself, close this page: someone may be trying to use your account.</p>"
            # nosemgrep: python.django.security.injection.raw-html-format.raw-html-format -- the token is html.escape'd with quote=True and CONFIRM_PATH is a constant; same test
            f"<form method=post action='{CONFIRM_PATH}'><input type=hidden name=token value='{html.escape(ask.token, quote=True)}'>"
            "<button type=submit>Yes, connect it</button></form>"
        )
        return _page("Connect your account", body)

    @app.post(CONFIRM_PATH)
    async def link_confirm(request: Request) -> HTMLResponse:
        form = urllib.parse.parse_qs((await request.body())[:4096].decode("utf-8", "replace"))
        account = await linker.confirm(form.get("token", [""])[0])
        if account is None:
            return _refused()
        return _page("Connected", f"<p>Connected as <b>{html.escape(account)}</b>. You can go back to Slack.</p>")

    return app


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Uvicorn would install its own SIGINT/SIGTERM handlers and swallow the bot's: the bot stops this server itself."""
        yield


async def serve(app: FastAPI, stop: asyncio.Event) -> None:
    config = uvicorn.Config(app, host=settings.slack_listen_host, port=settings.slack_listen_port, log_config=None, access_log=False)
    server = _Server(config)
    task = asyncio.create_task(server.serve())
    await stop.wait()
    server.should_exit = True
    await task
