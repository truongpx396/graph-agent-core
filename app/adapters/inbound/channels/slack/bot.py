"""The Slack channel for approvals (specs/030; docs/CHANNEL_PATTERNS.md 139): a person links their Slack user to their account, and a conversation that waits for them
reaches them as a direct message with Approve and Reject buttons.

    python -m app.adapters.inbound.channels.slack.bot      (`make slack-up` runs it as a container behind the front door)

It is a client of the chat API through the front door, like the CLI and the Telegram bot (specs/020): it acts as the account the person linked, with a token the door
verifies, and it never touches the queue or the graph (`tests/adapters/inbound/channels/test_channels_use_the_door.py`). It starts no conversation. A pause was reached
where the person was chatting (the web page, the CLI, Telegram) and Slack only helps them answer it:

- **They ask** with `/agent approvals`: every conversation of theirs that waits, as messages with buttons.
- **They are told** when a worker ends a turn at an approval (`app/ports/outbound/approval_hints.py`): the bot reads the hint, looks the pause up as the person and sends it.

The rules that make a button an approval are in `approvals.py`; each is a test. What this module adds is the order of the checks on a click: a click that is not from the
person the message was shown to, or not for a live record, or not the first, never reaches the API; and the API repeats the owner check for the signed-in account.

`/agent login` and `/agent logout` link and unlink (`link.py`). Everything the person sees is best-effort, and nothing here retries a decision: a decision the door refused is
undone (the claim released, the buttons put back) so the person can click again; one the API processed is never repeated.
"""
import asyncio
import logging
import signal
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

import httpx
import redis.asyncio as redis

from app.adapters.inbound.channels.approval_text import render
from app.adapters.inbound.channels.door import (
    SIGNIN_MESSAGES,
    Auth,
    Door,
    DoorRefusedError,
    make_http_client,
)
from app.adapters.inbound.channels.oauth import SignInRefusedError
from app.adapters.inbound.channels.slack import link, server
from app.adapters.inbound.channels.slack.api import (
    SlackApi,
    buttons,
    link_button,
    section,
)
from app.adapters.inbound.channels.slack.approvals import ApprovalStore, Pending
from app.adapters.inbound.channels.slack.link import LinkedAuth, LinkFlow, LinkStore
from app.core import metrics
from app.core.config import settings
from app.core.errors import ErrorCode
from app.core.slack_text import escape_mrkdwn
from app.platform.approval_hints import take_hint
from app.platform.logging_config import configure_logging
from app.platform.redis_client import get_client as get_redis_client
from app.platform.telemetry import configure_telemetry

logger = logging.getLogger(__name__)

COMMAND = "/agent"
_MAX_SHOWN = 5  # one command never posts more than this many messages: the rest are in the chat, and the person is told how many
_REPLY_CHARS = 500  # of what the agent said after a decision: a word of closure, not the conversation again
_HINT_WAIT_SECONDS = 2  # the hint loop's longest block, which is also the longest it takes to notice a stop

HELP = (
    f"*{COMMAND} approvals*: the actions waiting for your approval, with buttons\n"
    f"*{COMMAND} login*: connect your Slack user to your account (your own sign-in, in your browser)\n"
    f"*{COMMAND} logout*: disconnect it"
)

_REFUSALS = {
    **SIGNIN_MESSAGES,
    "not_linked": f"Your Slack user is not connected to an account yet. Run `{COMMAND} login` to connect it.",
}


def refusal_words(reason: str) -> str:
    return _REFUSALS.get(reason, SIGNIN_MESSAGES["credentials"])


class Channel:
    """How the bot reaches the front door as each Slack user who linked an account. Every use signs in again from the stored refresh token, so what the person may do
    is what the authorization server says today."""

    def __init__(self, http: httpx.AsyncClient, links: LinkStore) -> None:
        self.http = http
        self.links = links
        self._linked: dict[str, LinkedAuth] = {}

    async def door_for(self, user_id: str, domain: str) -> tuple[Door, str]:
        """(a door that acts as this Slack user's account in `domain`, that account's id). Raises `SignInRefusedError` when they cannot be signed in."""
        linked = self._linked.setdefault(user_id, LinkedAuth(self.http, self.links, user_id))
        principal = await linked.sign_in()
        if not principal:
            raise SignInRefusedError("credentials")  # a token with no subject names nobody
        auth: Auth = linked
        return Door(auth, channel="slack", domain=domain, http=self.http), principal


@dataclass
class Outcome:
    """What one stream of the worker's events after a decision came to."""

    text: str = ""
    paused: bool = False  # the agent went on and reached another approval
    error: bool = False
    code: str | None = None  # the API's error code; None for a refusal the door itself made (no sign-in, rate limit, unreachable)
    events: int = 0


class Bot:
    def __init__(self, api: SlackApi, channel: Channel, approvals: ApprovalStore, linker: LinkFlow) -> None:
        self.api = api
        self.channel = channel
        self.approvals = approvals
        self.linker = linker

    # --- the command ---

    async def on_command(self, form: dict[str, str]) -> None:
        """`/agent <what>`. Slack wants an answer in three seconds, so the server has already answered and this runs after, replying to the person alone."""
        response_url = form.get("response_url", "")
        try:
            await self._command(form)
        except Exception:
            await self.api.respond(response_url, "Something went wrong on my side. Try again shortly.")  # nobody else will say so: the request was acknowledged long ago
            raise  # and the listener counts it

    async def _command(self, form: dict[str, str]) -> None:
        user_id, response_url = form.get("user_id", ""), form.get("response_url", "")
        words = form.get("text", "").split()
        what = words[0].lower() if words else "approvals"
        if what == "approvals":
            await self._list(user_id, response_url)
        elif what == "login":
            name = form.get("user_name") or user_id
            url = await self.linker.login(user_id, name)
            minutes = max(1, settings.slack_link_state_ttl_seconds // 60)
            text = f"Sign in to connect your account. The link works once, for {minutes} minutes, and only for you."
            await self.api.respond(response_url, text, [section(text), link_button("Sign in", url)])
        elif what == "logout":
            removed = await self.linker.unlink(user_id)
            await self.api.respond(response_url, "Disconnected." if removed else "No account was connected.")
        else:
            await self.api.respond(response_url, HELP, [section(HELP, escaped=True)])

    async def _list(self, user_id: str, response_url: str) -> None:
        try:
            door, _ = await self.channel.door_for(user_id, settings.agent_domain)
            waiting = await door.waiting_approvals()
        except SignInRefusedError as exc:
            await self.api.respond(response_url, refusal_words(exc.reason))
            return
        except DoorRefusedError as exc:
            await self.api.respond(response_url, str(exc))
            return
        if not waiting:
            await self.api.respond(response_url, "Nothing is waiting for your approval.")
            return
        shown = already = 0
        for pause in waiting[:_MAX_SHOWN]:
            thread_id, domain = pause.get("thread_id"), pause.get("domain")
            if not isinstance(thread_id, str) or not isinstance(domain, str):
                continue
            result = await self.announce(user_id, thread_id, domain)
            shown += result == "shown"
            already += result == "already"
        more = len(waiting) - _MAX_SHOWN
        parts = [f"{shown} approval{'s' if shown != 1 else ''} sent to you as direct messages from this app."] if shown else []
        if already:
            parts.append(f"{already} already in your direct messages.")
        if more > 0:
            parts.append(f"{more} more are waiting: answer them in the chat.")
        await self.api.respond(response_url, " ".join(parts) or "Nothing waiting could be answered from Slack: open the chat.")

    # --- asking ---

    async def announce(self, user_id: str, thread_id: str, domain: str) -> str:
        """Sends one waiting conversation to its person as a message with buttons: "shown", "already" (this pause has a live message), "gone" (nothing waits, or this
        build cannot resume it) or "failed" (the person could not be reached, or Slack refused the message). Nothing is cancelled when it fails: the pause is not Slack's,
        and can still be answered where it began."""
        try:
            door, principal = await self.channel.door_for(user_id, domain)
            pause = await door.pending_approval(thread_id)
        except (SignInRefusedError, DoorRefusedError):
            return "failed"
        if pause is None or pause.get("resumable") is not True:
            return "gone"
        text = render(pause.get("tool_calls") or [], pause.get("items") or [])
        approval_id = pause.get("approval_id")
        pending = await self.approvals.create(
            user_id=user_id, principal=principal, thread_id=thread_id, domain=domain, approval_id=approval_id if isinstance(approval_id, str) else None, text=text
        )
        if pending is None:
            return "already"
        posted = await self.api.post(user_id, "An action needs your approval", [section(text), buttons(pending.token)])
        if posted is None:
            await self.approvals.forget(pending)  # no message, no buttons: nothing is left for a click to find, and the pause may be announced again
            metrics.channel_slack_approval_total.labels(outcome="not_shown").inc()
            return "failed"
        await self.approvals.attach_message(pending, *posted)
        metrics.channel_slack_approval_total.labels(outcome="shown").inc()
        return "shown"

    async def on_hint(self, hint: dict[str, Any]) -> None:
        """A worker ended a turn at an approval for this account. Tells every Slack user who linked it, each as themselves."""
        users = await self.channel.links.users_for(hint["principal"])
        if not users:
            metrics.channel_slack_hint_total.labels(outcome="not_linked").inc()
            return
        for user_id in users:
            try:
                _, principal = await self.channel.door_for(user_id, hint["domain"])
            except SignInRefusedError:
                metrics.channel_slack_hint_total.labels(outcome="failed").inc()
                continue
            if principal != hint["principal"]:
                continue  # the index still names a user who has since linked another account
            result = await self.announce(user_id, hint["thread_id"], hint["domain"])
            metrics.channel_slack_hint_total.labels(outcome={"shown": "shown", "already": "shown", "gone": "nothing_waiting"}.get(result, "failed")).inc()

    # --- answering ---

    async def on_interaction(self, payload: dict[str, Any]) -> None:
        """A click on a button of a message this bot sent. Nothing but a click on Approve or Reject of a live record, by the person it was shown to, and the first, goes on."""
        if payload.get("type") != "block_actions":
            return
        actions = payload.get("actions")
        action = actions[0] if isinstance(actions, list) and actions and isinstance(actions[0], dict) else {}
        action_id, token = action.get("action_id"), action.get("value")
        if action_id not in ("approve", "reject"):
            return  # the "Sign in" link button also reports its click; there is nothing to do
        user_id = (payload.get("user") or {}).get("id")
        response_url = str(payload.get("response_url") or "")
        if not isinstance(user_id, str) or not isinstance(token, str) or not token:
            await self.api.respond(response_url, "This button is not active any more.")
            return
        pending = await self.approvals.get(token)
        if pending is None:
            metrics.channel_slack_approval_total.labels(outcome="expired").inc()
            await self.api.respond(response_url, "This approval expired or was already handled.")
            await self._close_message(payload, "⌛ No longer pending.")
            return
        if pending.user_id != user_id:
            metrics.channel_slack_approval_total.labels(outcome="not_owner").inc()
            await self.api.respond(response_url, "This approval is not yours to give.")
            return
        if not await self.approvals.claim(token):
            metrics.channel_slack_approval_total.labels(outcome="duplicate").inc()
            await self.api.respond(response_url, "Already being handled.")
            return
        await self._decide(pending, approve=action_id == "approve", response_url=response_url)

    async def _close_message(self, payload: dict[str, Any], note: str) -> None:
        """Takes the buttons off the message a stale click came from, keeping what it said."""
        channel, ts = (payload.get("container") or {}).get("channel_id"), (payload.get("container") or {}).get("message_ts")
        said = next((b["text"]["text"] for b in (payload.get("message") or {}).get("blocks", []) if b.get("type") == "section" and isinstance(b.get("text"), dict)), "")
        if isinstance(channel, str) and isinstance(ts, str):
            await self.api.update(channel, ts, "No longer pending", [section(f"{said}\n\n{escape_mrkdwn(note)}".strip(), escaped=True)])

    async def _set(self, pending: Pending, note: str) -> None:
        """Rewrites the approval's message to say what became of it, without buttons."""
        if pending.channel and pending.ts:
            await self.api.update(pending.channel, pending.ts, note, [section(f"{pending.text}\n\n{note}")])

    async def _decide(self, pending: Pending, *, approve: bool, response_url: str) -> None:
        reached = asyncio.Event()  # set once the decision is on its way to the API
        try:
            await self._answer(pending, approve=approve, response_url=response_url, reached=reached)
        except Exception:
            if reached.is_set():
                # The API may have it, and it is not repeated: the pause's id makes a second decision a refusal, not a second run. The person is told to look, not to click.
                await self.api.respond(response_url, "I could not confirm what happened to your decision. Check the chat before deciding again.")
            else:
                await self._undo(pending, "Something went wrong on my side and your decision was not applied; click again to retry.", response_url)
            raise  # the listener counts it

    async def _answer(self, pending: Pending, *, approve: bool, response_url: str, reached: asyncio.Event) -> None:
        """Applies one decision. `reached` is set the moment it is sent to the API."""
        mark = "✅ Approved" if approve else "❌ Rejected"
        await self._set(pending, f"{mark}. Working on it…")
        try:
            door, principal = await self.channel.door_for(pending.user_id, pending.domain)
        except SignInRefusedError as exc:  # explained to the person, and nothing was sent
            await self._undo(pending, refusal_words(exc.reason), response_url)
            return
        if principal != pending.principal:
            await self._undo(pending, "This approval was asked of an account you had linked earlier, so nothing was decided. Ask again to get a new one.", response_url)
            return
        reached.set()  # from here the API may have the decision: only the door's own refusal, below, is a reason to ask again
        outcome = await self._collect(door.stream_resume(pending.thread_id, approved=approve, approval_id=pending.approval_id))
        if outcome.error and outcome.code is None and outcome.events == 1:
            # The door refused the decision itself (rate limit, unreachable, sign-in): it never reached the agent, so it can be made again.
            metrics.channel_slack_approval_total.labels(outcome="resume_failed").inc()
            await self._undo(pending, f"{outcome.text} Your decision was not applied; click again to retry.", response_url)
            return
        await self.approvals.finish(pending)
        if outcome.code == "approval_superseded":
            metrics.channel_slack_approval_total.labels(outcome="superseded").inc()
            await self._set(pending, "⌛ This was already answered or replaced, so nothing ran.")
            return
        if outcome.code == ErrorCode.APPROVAL_OWNER_ONLY.value:  # somebody else's account: not this person's to answer (specs/038 US7)
            metrics.channel_slack_approval_total.labels(outcome="not_owner").inc()
            await self._set(pending, f"🔒 {outcome.text}")
            return
        metrics.channel_slack_approval_total.labels(outcome="approved" if approve else "rejected").inc()
        said = outcome.text.strip()
        if len(said) > _REPLY_CHARS:
            said = said[: _REPLY_CHARS - 1] + "…"
        if outcome.error:
            result = f"{mark}, but the agent reported a problem: {said or 'no details'}"
        elif outcome.paused:
            result = f"{mark}. The agent went on and needs another approval, sent to you below."
        else:
            result = f"{mark}." + (f" The agent says: {said}" if said else "")
        await self._set(pending, result)
        if outcome.paused:
            await self.announce(pending.user_id, pending.thread_id, pending.domain)

    async def _collect(self, events: AsyncGenerator[dict[str, Any], None]) -> Outcome:
        out = Outcome()
        async with aclosing(events) as stream:  # an early return leaves a stream open for the event loop's finalizer to close what it abandoned
            async for event in stream:
                out.events += 1
                kind = event.get("type")
                if kind == "token":
                    out.text += str(event.get("content", ""))
                elif kind == "retry":
                    out.text = ""  # rejected or replaced: what follows is the answer
                elif kind == "error":
                    return Outcome(text=str(event.get("content", "")), error=True, code=event.get("code"), events=out.events)
                elif kind == "approval_required":
                    out.paused = True
                    return out
        return out

    async def _undo(self, pending: Pending, note: str, response_url: str) -> None:
        """Put the buttons back and release the claim, so a decision that did not land can be made again."""
        await self.approvals.release(pending.token)
        if pending.channel and pending.ts:
            await self.api.update(pending.channel, pending.ts, "An action needs your approval", [section(pending.text), buttons(pending.token)])
        await self.api.respond(response_url, note)


# --- the process ---


async def _listen(bot: Bot, client: redis.Redis, stop: asyncio.Event) -> None:
    """Reads the hints for this bot's tenant and acts on each. A hint that cannot be handled is dropped (the person can still ask, or answer in the chat); it never ends the loop."""
    while not stop.is_set():
        try:
            hint = await take_hint(client, link.tenant(), timeout_seconds=_HINT_WAIT_SECONDS)
            if hint is not None:
                await bot.on_hint(hint)
        except Exception as exc:  # noqa: BLE001 - one bad hint, or Redis away for a moment, must not end the loop that serves everyone
            metrics.channel_slack_hint_total.labels(outcome="failed").inc()
            logger.warning("slack_hint_failed", extra={"error_class": type(exc).__name__})
            await asyncio.sleep(5)


def check_settings() -> None:
    """Refuse to start a bot that is set up half-way, before it takes a single request."""
    problems = []
    if not settings.slack_bot_token.startswith("xoxb-"):
        problems.append("SLACK_BOT_TOKEN must be the app's bot token (xoxb-...)")
    if len(settings.slack_signing_secret) < 16:
        problems.append("SLACK_SIGNING_SECRET must be the app's signing secret (Basic Information)")
    if not settings.slack_team_id.startswith("T"):
        problems.append("SLACK_TEAM_ID must be the workspace's id (T...): the one workspace this bot serves")
    if settings.auth_mode == "headers":
        problems.append("AUTH_MODE=headers names nobody to link a Slack user to: use AUTH_MODE=identity")
    if problems:
        raise SystemExit("The Slack bot cannot start: " + "; ".join(problems))
    link.check_settings()


async def run() -> None:
    check_settings()
    redis_client = get_redis_client()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    links = LinkStore(redis_client, settings.slack_link_key)
    async with httpx.AsyncClient(timeout=10) as http, make_http_client() as door_http:
        api = SlackApi(http, settings.slack_bot_token)
        bot = Bot(api, Channel(door_http, links), ApprovalStore(redis_client, ttl_seconds=settings.slack_approval_ttl_seconds), LinkFlow(links, door_http, api))
        async with asyncio.TaskGroup() as group:
            group.create_task(_listen(bot, redis_client, stop))
            group.create_task(server.serve(server.build_app(bot, bot.linker), stop))
            logger.info("slack_channel_started", extra={"tenant": link.tenant()})
    logger.info("slack_channel_stopping")


if __name__ == "__main__":
    configure_logging(service="agent-core-slack")
    configure_telemetry("agent-core-slack")
    asyncio.run(run())
