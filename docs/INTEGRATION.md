# Driving graph-agent-core from another system

For whoever writes an adapter that lets an agent platform, a scheduler or a bot run this agent. It assumes no knowledge of the code. Three things
describe the runtime, and this guide ties them together:

| Where | What it tells you |
|---|---|
| [`openapi.json`](../openapi.json) (also served at `/openapi.json`) | The shape of every request, response and event |
| `GET /v1/runtime` | What this deployment serves: its agents (domains), their tools and tiers, and what it cannot do |
| [`tests/contract/recordings/`](../tests/contract/recordings/) | Whole exchanges recorded from the real code, one file per situation. A test fails when one changes |

## Choose how to integrate

| Way | Use it for | Notes |
|---|---|---|
| **HTTP with server-sent events** (this guide) | Running turns | The runtime is a service: there is no local program to start |
| **MCP gateway** | Letting another agent *read* the employee directory or operations data | Read tools only: no turns and no writes. A token with scope `ecorp:read` for `/ecorp/mcp`, or `ops:read` for `/ops/mcp` (operators' tenants only) |
| **Another agent protocol** | A platform that has standardised on one | Write a translator beside the API, not inside the agent ([ARCHITECTURE.md](ARCHITECTURE.md), driving adapters) |
| **An adapter this repository has** | [Paperclip](https://github.com/paperclipai/paperclip) | [`integrations/paperclip/`](../integrations/paperclip/README.md): a registered platform, with approvals as Paperclip cards. Not yet run against a real Paperclip |

## What a platform needs, and where it is

| Need | Here |
|---|---|
| Start a turn, and retry safely | `POST /chat/stream/queued` with a `replay_key` |
| Continue a conversation | Reuse `thread_id`. `GET /chat/sessions/{thread_id}/messages` reads it back |
| Events with stable identities | Each frame has a position (`id:`), each tool call a `call_id` |
| Decisions a person makes later | `approval_required` with an `approval_id`; `GET /chat/approvals` lists what waits |
| Stop | `POST /chat/cancel` |
| Steer a running turn, queue follow-ups | **Not supported.** The runtime card says `false` |
| Usage and cost | A `usage` event on each finished turn; `GET /usage` for totals and limits |
| Health | `GET /health`, `GET /health/ready` |
| Discovery | `GET /v1/runtime` |
| Act for a person | A token for that person, below |
| Your platform has its own users | Register it once; it signs for them ([below](#a-platform-with-its-own-users)) |

## Identity

In production every request goes through the front door with `Authorization: Bearer <access token>`. For a person with an account here (a platform with
its own users signs its [own tokens](#a-platform-with-its-own-users) instead), the deployment's authorization server issues the
token for the client `api-<tenant>`, with the API's address as its audience (ask for it with `resource`) and the scope `api:chat`. The tenant is the
token's `owner` and the person its `sub`. **No request field names a tenant or a user.** (`X-Tenant-Id` and `X-Principal-Id` are read only by a
deployment run with `AUTH_MODE=headers`, which is for development.)

The client allows the authorization-code flow with PKCE, and refresh tokens. It accepts only the redirect addresses registered on it, and
`make front-door-bootstrap` writes that list with no option for yours: adding your platform's address is a manual step.

- **For a person** (the usual case): use that person's own token. The conversations, approvals, limits and cost are theirs.
- **As itself** (a schedule, a routine): create an ordinary user for the platform in the tenant's organization and sign it in the same way. The
  Telegram channel signs a person in this way without a browser ([`oauth.py`](../app/adapters/inbound/channels/oauth.py)). The `api-<tenant>`
  client has no client-credentials grant, and what such a token would carry has not been checked. Send `unattended` or `read_only`, and give the
  user its own spend limit (`make budget-policy`).

**Who can approve.** The runtime cannot tell whether a person made a decision: whoever holds the conversation owner's token can approve its pauses.
Send `approved: true` only for a decision a person made. Nobody else's token can answer it (404), so an approvals inbox is per person.

### A platform with its own users

Its users need no account here. An operator **registers** the platform once, with its public key; the platform then signs a short token for the user it is
serving, and sends it like any access token. The rules are in [the contract](../specs/025-agent-runtime-contract/contracts/platform-token.md).

1. Make an RSA key (2048 bits or more) and keep the private half. Send the operator the public half, the tenants and the domains you need.
2. The operator adds it to `platforms.json` and restarts the front door.
3. For each request, sign (RS256): `{"iss": "<your name>", "aud": "<the API's address>", "tenant": "north", "sub": "<your user>", "iat": now, "exp": now + 120}`.
   At most five minutes.
4. Send `X-Domain` with **every** request, once. Without it the domain is `ecorp`.

What you get:

- Your tenants and users are new here, named `<your name>~<tenant>` and `<your name>~<user>`. They share nothing with anyone else's, even under the same names.
- Approvals: your user's answer goes through you (`POST /chat/resume`). It is allowed unless your registration switched it off; then you can only cancel.
- `GET /chat/approvals?domain=*` lists what waits for that user.
- Limits for each tenant and user as above, and one for your platform as a whole. A 403 means the registration does not give what you asked for: the tenant,
  the domain, the route or the approval.
- Your users cannot sign in to this web page, and the MCP gateway does not accept your tokens.

**What you promise:** you send an answer to an approval only when a person made it. Where nobody can be asked (a schedule, a routine), send `unattended`,
which declines every pause, or `read_only`.

**For the operator, before registering:**

| What an approved or automatic call reaches | Whose |
|---|---|
| Conversations, memories, documents, support tickets, CRM records, sandboxes | The platform's own tenant |
| The `ops` domain: the incident log and the deployment's metrics | **Everyone's.** Do not list it unless you mean that |
| Team channel: a support escalation, a sales handoff | **Yours.** The message starts with the tenant, so it names the platform |
| Web fetches and searches, model calls | Your network and your bill |

- **Spend.** A platform's tenant has no credit wallet, and a tenant without one is never refused for credits, even with `CREDITS_ENFORCEMENT` on. What bounds it
  is the app's caps (`MAX_COST_USD_PER_TENANT_PER_DAY`, 200 by default; `make budget-policy` for one tenant) or a wallet you open for it.
- **To stop a user:** `make authlimit-block TENANT=<name>~<tenant> SUB=<name>~<user>`. **To stop the platform:** remove its entry and restart the front door.
- **A new key without a gap:** list both public keys in the file, restart, let the platform switch, remove the old one.
- Nothing proves a person gave an approval: you are trusting the platform's promise. Each answer is logged (`approval_answered`) with the tenant and user.

**Limits at the door.** Starting a turn and answering an approval are limited for each tenant and each person (30 and 10 a minute by default, bursts
of 10 and 5: [`routes.json`](../services/authlimit/routes.json)). Reading and cancelling are never limited. A refusal is HTTP 429 with `Retry-After`.

## Run a turn

`POST /chat/stream/queued` with `X-Domain: <agent id from the card>` (default `ecorp`; an unknown one is a 422):

```json
{"thread_id": "ticket-4821", "message": "How is ticket 4821?", "replay_key": "run-93f1"}
```

`message` is up to 32,000 characters, `thread_id` up to 200, `images` up to 4. A run that takes longer than the deployment's limit (60 seconds by default)
ends with `timeout`. A `thread_id` belongs to whoever uses it first; to anyone else it is a
404. These flags only make a turn stricter or safer to repeat:

| Flag | Effect |
|---|---|
| `read_only` | The model is offered only tools that read |
| `require_approval` | An approval before every tool call |
| `unattended` | Nobody can approve: the runtime declines every pause |
| `replay_key` | The same key again returns the first turn instead of running another (see below) |

The answer is a server-sent event stream. Each frame is `id: <position>` and `data: <one JSON event>`. A line starting with `:` is a keepalive, sent
after 15 seconds of silence, so set your read timeout well above that. The `X-Request-Id` header names the job. The stream ends after one terminal
event: `done`, `approval_required` or `error`.

Before a stream starts, a refusal is an HTTP status: 401, 403, 429 or 503 from the door (`{code, message, details}`), 404 for a conversation that is
not yours, 422 for a bad request. `POST /chat/resume` has one 403 of its own, `approval_owner_only` (see Approvals).

### Events

**Ignore a `type` you do not know.** A later version may add one.

| `type` | Means | Do |
|---|---|---|
| `status` | `state: queued` (accepted), then `started` (a worker has it) | Until `started`, show it as waiting |
| `token` | A piece of the answer | Append it |
| `retry` | The text since the last pause (or the start) is taken back | Discard it |
| `tool_start` | A call began: `call_id`, `label`, `tier`, `args`, sometimes `subject`; a subagent's own call also `subagent` and `parent_call_id` | Show the label, not the tool's name. Show a subagent's call under the call `parent_call_id` names |
| `tool_end` | It ended: `outcome` is `ok`, `error` or `refused`; `duration_ms`, sometimes `summary` (on `error`: why, when known); on a connected-app call whose app must be connected first, `connect` (`kind`, `app`, `app_name`, `message`): offer to connect it, and the person asks again | Pair it by `call_id` (with `parent_call_id`, if it has one), never by order |
| `approval_required` | **Terminal.** Paused for a person | Store it, then ask |
| `compacted` | Older history was summarised | Nothing |
| `citations` | The sources the answer cited | Show them |
| `followups` | Suggested next questions | Optional |
| `system_note` | Something about the conversation, not this answer | Show it |
| `usage` | The turn's tokens and cost | Store it |
| `done` | **Terminal.** Finished. `message_id` names the answer, when the turn ended in one | Keep it to rate the answer |
| `error` | **Terminal.** `code`, `message`, `details.kind` | See Errors |

## Approvals

- `approval_required` carries `approval_id` and one item for each call: `call_id`, `tier`, `title`, `effect`, `target`, `visible_to`, `reversible`.
  Show those. The raw arguments are in `tool_calls`.
- All the calls of a pause are decided together. Arguments cannot be edited.
- `approvable_by` is there when a call would act through somebody's own connected account: `accounts` names it, and `you` says whether that person is the
  caller. When `you` is false, show the pause without buttons: approving or rejecting it is a 403 `approval_owner_only`. Cancelling still works.
- Answer with `POST /chat/resume` and the same `X-Domain`: `{"thread_id": …, "approved": true, "approval_id": …}`. **Always send `approval_id`.**
  Without it the answer applies to whatever pause is waiting when a worker takes it.
- The answer has its own stream. It may pause again. `approval_superseded` means another pause replaced yours and nothing was decided: read the
  current one. `checkpoint_lost` means nothing was waiting.
- To rebuild the card after a restart: `GET /chat/sessions/{thread_id}/pending_approval`. For everything waiting: `GET /chat/approvals?domain=*`.
- A declined call produces no `tool_start` or `tool_end`.
- A new message while a pause waits is refused (`pending_approval`).
- With `unattended`, no event says a call was declined. Only the answer's words do.
- A pause waits until it is answered or cancelled, or the conversation is deleted (by its owner, or by retention where
  `CHECKPOINT_RETENTION_DAYS` is set).

### Autonomous mode

A request MAY carry `autonomous: true`, when a person asked for it for that message. The writes `GET /v1/runtime` marks `auto_approve` then run
with no pause, and their `tool_start` carries `auto_approved: true`: say so to the person. Outward calls still pause, and so does everything after
one in the same conversation. It does nothing for a registered platform's users, with `unattended`, or where the operator has not turned it on
(specs/028).

## Stop, retry, reconnect

- **Stop:** `POST /chat/cancel {"thread_id": …}`. **Read the outcome from the turn's own stream**, which ends with `error` code `cancelled`. The cancel
  request has a stream of its own: it says `cancelled` when it ended a pause, and may say `thread_busy` while the turn is still running, which does
  not mean the stop failed. A turn still queued never runs.
- **Reconnect:** `GET /chat/stream/{request_id}` with `Last-Event-ID: <last position you handled>`. The turn runs whether or not anyone is reading, and
  its events are kept for five minutes after the last one.
- **No response to your request:** send it again with the same `replay_key`. For **five minutes from the first request** you get the first turn's
  stream; after that it is a new turn. Without a key, the same message, images, `read_only` and `require_approval` within 10 seconds do the same. An
  approval answer needs no key: a repeat is refused (`thread_busy` while the first still runs, then `approval_superseded` or `checkpoint_lost`).
- **One turn at a time** for each conversation: a second is refused (`thread_busy`).
- **No worker:** `queued`, then `worker_unreachable` if no worker took the job within 30 seconds, whether none is running or all are busy. **The job is
  withdrawn and will not run,** so sending it again is safe, with the same `replay_key` or a new one. An approval answer withdrawn this way decided
  nothing: the pause still waits.
- **A worker dies mid-turn:** after some minutes another may take the job over, an approval answer included. `started` arrives again, then `retry`.
  A call that was running when the first died may be announced again under the same `call_id`; the runtime's write tools take the same call twice
  without writing twice. A turn that had reached another pause ends with its `approval_required`. If the turn cannot be continued the stream ends with
  `worker_lost`.

## Compacting a conversation

`POST /chat/compact {"thread_id": …}` with the conversation's `X-Domain` summarizes its earlier turns now and keeps the latest exchange. It answers with a
stream like a turn's: `status`, then `compacted`, `system_note` and `done`; or `system_note` and `done` when only one exchange is there; or one `error`
(`pending_approval`, `thread_busy`, a spend limit, `timeout`, `internal`) with the conversation unchanged. It spends a model call and is limited as a turn
is. A long history is compacted without being asked, so you never have to call it.

## Errors

Switch on `code`, show `message`, and use `details.kind` for the tone: `blocked` (a rule said no: show it neutrally, and who can change it), `failed`
(something went wrong), `lost` (what you were waiting for or answering is gone). `cancelled` has no kind.

| Code | Kind |
|---|---|
| `tenant_budget_exceeded`, `personal_budget_exceeded`, `insufficient_credits`, `moderation_blocked`, `pending_approval`, `approval_owner_only`, `thread_busy` | `blocked` |
| `timeout`, `internal`, `budget_check_unavailable`, `no_progress` | `failed` |
| `approval_superseded`, `checkpoint_lost`, `worker_unreachable`, `worker_lost` | `lost` |
| `cancelled` | none |

## Usage and cost

`usage` gives `model`, `route`, `input_tokens`, `output_tokens`, `cached_input_tokens` (the part of the input the provider served from its prompt cache), `cost_usd` and `model_calls` for the whole turn, delegated calls and the calls before
a pause included. **`null` means unknown, never zero.** Only a turn that finishes sends it: a paused, failed or cancelled one does not, though the
model calls that completed are still counted in `GET /usage`. After a worker takes a turn over, the call the dead one was making is not counted.

## Ratings

`POST /chat/feedback {"thread_id": …, "message_id": …, "rating": "up" | "down", "comment": …}` with the same `X-Domain` answers 204. `message_id` comes from
`done`, or from `GET /chat/sessions/{thread_id}/messages`, which also returns the caller's `rating`. Rating again replaces. The rating and comment are put on
the answer's trace for a person to read; nothing the agent does depends on them. Send it only for something a person actually said.

## Before sending work

1. `GET /health/ready` (no token): 200 or 503, with the failing checks and any warnings. It does not check that a worker serves your domain.
2. `GET /v1/runtime`: the agent you want is listed, and the capabilities you rely on are `true`. `version` is the API contract's version: within one
   major version, changes only add.

## A minimal adapter

This code is run against the runtime by [the guide's test](../tests/contract/test_integration_guide.py). It sends a turn or an approval answer, reads
it to its end, and reads on from the last position if the connection drops.

<!-- adapter: the test runs this block -->
```python
import asyncio
import json

import httpx

TERMINAL = {"done", "error", "approval_required"}


def new_turn():
    return {"text": "", "draft": "", "outcome": None, "tools": {}, "approval": None, "usage": None, "error": None}


def fold(turn, event):
    """One event into what a platform keeps. A type it does not know is ignored."""
    kind = event["type"]
    if kind == "token":
        turn["draft"] += event["content"]
    elif kind == "retry":
        turn["draft"] = ""
    elif kind == "tool_start":
        turn["tools"][event["call_id"]] = {"label": event["label"], "tier": event["tier"], "outcome": None}
    elif kind == "tool_end":
        turn["tools"].setdefault(event["call_id"], {})["outcome"] = event["outcome"]
    elif kind == "usage":
        turn["usage"] = event
    if kind in TERMINAL:  # what has been said now stays: a later `retry` cannot take it back
        turn["text"], turn["draft"] = turn["text"] + turn["draft"], ""
    if kind == "approval_required":
        turn["outcome"], turn["approval"] = "waiting", {"id": event["approval_id"], "items": event["items"]}
    elif kind == "done":
        turn["outcome"], turn["approval"] = "done", None
    elif kind == "error":
        turn["error"] = event
        turn["outcome"] = "cancelled" if event.get("code") == "cancelled" else (event.get("details") or {}).get("kind", "failed")


async def run(http, path, body, headers, turn=None):
    """`path` is /chat/stream/queued or /chat/resume. Pass a paused turn back in with the answer to its approval."""
    turn = turn or new_turn()
    request_id, position = None, None
    for attempt in range(5):
        if request_id is None:
            request = http.stream("POST", path, json=body, headers=headers)
        else:
            after = {"Last-Event-ID": position} if position else {}
            request = http.stream("GET", f"/chat/stream/{request_id}", headers={**headers, **after})
        try:
            async with request as response:
                response.raise_for_status()
                request_id = response.headers["X-Request-Id"]
                frame_id = None
                async for line in response.aiter_lines():
                    if line.startswith("id: "):
                        frame_id = line[4:]
                    elif line.startswith("data: "):
                        event = json.loads(line[6:])
                        fold(turn, event)
                        position = frame_id  # only once handled, or a drop in between would skip the event
                        if event["type"] in TERMINAL:
                            return turn
        except httpx.TransportError:
            if request_id is None:
                raise  # nothing came back: the caller sends it again, with the same `replay_key`
        await asyncio.sleep(0.5 * 2**attempt)
    raise ConnectionError("the stream could not be read to its end")
```

A platform then stores `thread_id` to continue the conversation, turns `outcome == "waiting"` into an item for the person who owns it, and answers
that item with `run(http, "/chat/resume", {"thread_id": …, "approved": …, "approval_id": …}, headers, turn)`.

## The recorded exchanges

Values that differ on every run (times, ids, positions) are replaced with fixed ones of the same shape. The identity headers are left out.

| Recording | Situation |
|---|---|
| [plain-answer](../tests/contract/recordings/plain-answer.json) | A question answered without a tool |
| [tool-call](../tests/contract/recordings/tool-call.json) | One read-only call |
| [parallel-tools](../tests/contract/recordings/parallel-tools.json) | Two calls of one tool, ending out of order |
| [approval-approved](../tests/contract/recordings/approval-approved.json) | A write pauses, is read again, is approved |
| [approval-declined](../tests/contract/recordings/approval-declined.json) | The person declines |
| [stale-approval](../tests/contract/recordings/stale-approval.json) | An old answer is refused; so is one when nothing waits |
| [message-while-paused](../tests/contract/recordings/message-while-paused.json) | A new message while a pause waits |
| [unattended-write](../tests/contract/recordings/unattended-write.json) | A write with nobody to approve it |
| [cancel-mid-stream](../tests/contract/recordings/cancel-mid-stream.json) | Stop while the answer streams |
| [cancel-while-paused](../tests/contract/recordings/cancel-while-paused.json) | Stop a paused turn |
| [answer-rewritten](../tests/contract/recordings/answer-rewritten.json) | `retry` |
| [dropped-connection](../tests/contract/recordings/dropped-connection.json) | Reading on from a position |
| [worker-takeover](../tests/contract/recordings/worker-takeover.json) | A worker dies and another continues |
| [approval-worker-takeover](../tests/contract/recordings/approval-worker-takeover.json) | A worker dies after the approved call ran |
| [worker-unreachable](../tests/contract/recordings/worker-unreachable.json) | No worker takes the job; it is withdrawn and sent again |
| [budget-blocked](../tests/contract/recordings/budget-blocked.json) | A spending limit refuses the turn |
| [connect-first](../tests/contract/recordings/connect-first.json) | A connected-app tool whose app the person has not connected: `tool_end` carries `connect` |
