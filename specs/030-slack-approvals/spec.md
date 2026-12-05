# Feature Specification: approving a paused action from Slack

**Feature Branch**: `feat/slack-approvals`

**Created**: 2026-12-05

**Status**: Built, **never run against a real Slack workspace** (see "Not verified"). It is "Part 2" of [specs/029](../029-connectors/spec.md).

**Input**: "now a new PR for slack approval pls" (the second half of "receive critical notifications ... as well as make approval for certain actions on the Slack platform").

## Why

A conversation that reaches a write or outward tool stops and waits for a person (constitution Principle II). Today that person must be looking at the web page, the CLI or Telegram. A team that lives in Slack wants the same pause to find them there, show what the agent wants to do, and let them press **Approve** or **Reject**.

A Slack channel is not a person, and an incoming webhook cannot receive a click (specs/029 Part 2, items 1 to 4). This feature adds what those four items said was missing: a Slack app with a bot token, a signed inbound listener, a link from a Slack user to an account, and the button rules Telegram already has (CHANNEL_PATTERNS 92).

It is a client of the chat API through the front door, exactly as the CLI and the Telegram bot are (specs/020): it acts as the account the person linked, and it never reaches the queue or the graph.

## User stories

### User Story 1 - A person links their Slack user to their account (P1)
1. **Given** a person in the workspace, **When** they run `/agent login`, **Then** they get a one-time button to the authorization server's own login page, and after signing in a confirmation page that names both sides ("connect Slack user X to account Y").
2. **Given** that page, **When** they press **Connect**, **Then** the link is saved and they are told in a direct message. Nothing is bound before that press.
3. **Given** a link, **When** they run `/agent logout`, **Then** it is deleted. A refused refresh (a disabled person) deletes it too.

### User Story 2 - They are told when something waits (P1)
1. **Given** a linked person whose turn ends at an approval pause, **When** the worker publishes the pause, **Then** a hint reaches the bot, which looks the pause up *as that person* and sends them a direct message: what each tool wants to do and its arguments, with **Approve** and **Reject**.
2. **Given** an unattended turn (autonomous mode), **Then** no hint is sent and nothing is shown: a pause there is declined, never approved.
3. **Given** a hint for a person who is not linked, or not the owner, **Then** nothing is sent.

### User Story 3 - They can ask (P1)
1. **Given** `/agent approvals`, **Then** every conversation of theirs that waits is shown the same way (at most five at once, with a count of the rest).
2. **Given** a pause that is already shown, **Then** it is not shown again.

### User Story 4 - A click is a decision, once (P1)
1. **Given** a message with buttons, **When** the person it was shown to presses one in time, **Then** the conversation resumes with that decision, the message is rewritten to say what was decided, and the agent's closing words are posted.
2. **Given** anyone else's click, a second click, a click on an expired record or one for another workspace, **Then** the API is not called and nothing changes.
3. **Given** the door refuses the decision (a 4xx, a network failure), **Then** the claim is given back and the buttons come back so the person can click again. A decision the API processed is never repeated.

## Edge cases
- Slack sends interactivity requests that need an answer in three seconds: the listener acknowledges at once and does the work in the background (a failure is counted and logged, never raised to Slack).
- A request with a bad or missing signature, a timestamp older than five minutes or a body over 500,000 bytes is a 401 and nothing is read from it.
- A request signed for a workspace other than `SLACK_TEAM_ID` is refused.
- A click on an expired approval only says it expired. It never cancels the pause (that would stop a turn that may be running by then).
- Hints are at-most-once (a Redis list, popped): a hint lost to a crash is recovered with `/agent approvals`.

## Constitution check

- **I, tenant isolation:** the bot serves one tenant (`SLACK_TENANT`, else `DEFAULT_TENANT`) and refuses a link whose token names another. The hint list is per tenant (`approval:hints:{tenant}`). Every call to the API carries the linked person's own token, so the tenant is the token's, never a field of the Slack payload.
- **II, approval (non-negotiable):** *the only thing that approves is a click by the owner.* The button's token is random and carries no subject; the record names the Slack user it was shown for and the account it acts as; a click by another Slack user, a replayed click, an expired record and a duplicate never reach the API; the API repeats the owner check for the signed-in account, and `approval_id` makes a duplicate resume harmless (`approval_superseded`). Expiry never acts. A hint creates no approval and starts no turn: it only makes the bot look. The bot never cancels a pause. Nothing is made `auto_approvable`.
- **III, typed tools:** unchanged. No tool is added.
- **IV, exactly-once:** the decision is one `/chat/resume` call guarded by a `SET NX` claim and the pause's own `approval_id`; the side effect itself is still guarded by the tool's `idempotent()` as before. The hint is a notification, not a side effect.
- **V, observable failure:** `channel_slack_request_total{kind,outcome}`, `channel_slack_approval_total{outcome}`, `channel_slack_link_total{step,outcome}`, `channel_slack_hint_total{outcome}` and `agent_approval_hint_total{outcome}`; the background work is wrapped so a failure is a count and a log line with the ids, never a silent drop.
- **VI, untrusted content:** the text of a pause (a tool's arguments, which a model wrote) is escaped for Slack (`& < >`, CHANNEL_PATTERNS 138) and clipped, so a model cannot ping a channel or build a link inside an approval. The payload of a click is trusted only after its signature; its `user`, `team` and `value` are checked against the record, not acted on.

## What was built

- `app/adapters/inbound/channels/slack/`: `signature.py` (v0 HMAC over the raw body), `server.py` (the listener: `/slack/commands`, `/slack/interactivity`, the link callback and confirmation pages), `bot.py` (the flow), `approvals.py` (the record, the claim, the shown-marker), `link.py` (the link store and flow), `api.py` (the Slack Web API calls and block builders).
- `app/adapters/inbound/channels/approval_text.py`: how a pause is worded in plain text, moved out of Telegram so the two channels say it the same way.
- A port, `approval_hints` (`app/ports/outbound/approval_hints.py`), with a Redis adapter. The worker calls it after it publishes an `approval_required` event of an attended turn. The mechanics both ends share (the key, the bound, the expiry) are in `app/platform/approval_hints.py`; an inbound adapter may not import an outbound one.
- `Door` gained `waiting_approvals()` and `pending_approval(thread_id)`.
- The front door's routing: `/slack/commands` and `/slack/interactivity` (charged to the address under `webhook`) and the two link pages (under `signin`), since Slack cannot carry the door's token. `make slack-up`, a `slack-bot` service in dev and prod (profile `slack`), `make front-door-bootstrap ARGS="--slack-link-url <public>"` to register the link's return address.
- The Connectors page says plainly that a channel there carries notices and that approving is `/agent` in Slack, linked.

## Setup

In the Slack app: bot token scope `chat:write`; the slash command `/agent` with the request URL `<SLACK_PUBLIC_URL>/slack/commands`; Interactivity on, with `<SLACK_PUBLIC_URL>/slack/interactivity`; the Messages tab of App Home on. Then `SLACK_BOT_TOKEN`, `SLACK_SIGNING_SECRET`, `SLACK_TEAM_ID`, `SLACK_TENANT`, `SLACK_PUBLIC_URL` and `SLACK_LINK_KEY` (a Fernet key), `AUTH_MODE=identity`, and `make front-door-bootstrap ARGS="--slack-link-url <SLACK_PUBLIC_URL>"`. In development Slack reaches the bot through a public tunnel. `.env.example` has each setting.

## Not verified

None of this was run against a real Slack workspace, a real Casdoor refresh, or built containers. It was exercised against fakes and the hermetic suite.
- **Slack's signing of a button click** is assumed to be the same v0 signature as a slash command. Slack's signature page does not list interactivity payloads, so this is the first thing to check.
- **Slack's retries** of an interactivity request are not documented there; a retried click is harmless here (the claim and `approval_id`), but it was not seen.
- **Whether a direct message needs the Messages tab of App Home** is not confirmed.
- **Refresh-token rotation** against the real authorization server (a link refreshes into a token each time) was not measured.
- **The `/agent login` ephemeral button** depends on how the Slack client renders it.

## Gaps (open on purpose)
- **One workspace and one tenant per process.** The operator sets the environment; it is not self-service on the Connectors page. A second workspace is a second process.
- **Hints are at-most-once.** A hint lost between the worker and the bot is not retried; `/agent approvals` finds the pause.
- **A crash after a claim blocks a re-click for up to 10 minutes** (the claim's TTL).
- **Whoever controls a linked Slack account acts as the person**, as with Telegram (CHANNEL_PATTERNS 94).
- **The person is the token's `sub`.** The hint names the principal, and the bot compares it with the linked account's id; authlimit's principal claim is configurable (`AUTHLIMIT_PRINCIPAL_CLAIM`, default `sub`), and the two must agree.
- **No header mode.** The bot needs `AUTH_MODE=identity`.
- **The link code is a near copy of Telegram's.** A third channel is the time to extract it.
- **Expiry is lazy:** buttons stay on screen after the record expires, and say so when pressed.
- **There is no on/off flag.** Running the process is the switch. The worker writes hints whether or not a bot reads them (a bounded list that expires).
- **Socket Mode** (a connection from the bot to Slack, no public address) is a possible second transport for a deployment that cannot expose one; it was not built.
- **No approving from a channel.** Approvals are direct messages to the owner only; a channel message would show a pause to people who cannot decide it.
