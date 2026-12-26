# Feature Specification: Autonomous Mode, Slack Notices and Approving from Slack

**Feature Branches**: `feat/autonomous-mode` (#338), `feat/connectors-page` (#353), `feat/slack-approvals` (#358)

**Created**: 2026-12-01 (028), 2026-12-05 (029, 030)

**Covers**: specs/028, specs/029 and specs/030: what may be written without asking, where a tenant hears about what matters, and answering a pause from Slack. All three move the edges of one rule, that a
person approves a write (constitution Principle II). Ids of 029 and 030 carry their number (`030-FR-001`); an id without one is 028's ([how grouped specs work](../README.md#grouped-specs)).

| Part | Status | Input |
|---|---|---|
| 1. Autonomous mode (028) | Built and merged. It amended constitution Principle II (3.0.0); merging the pull request was the maintainer's sign-off | "consider add 'autonomous run' mode compared to 'normal run' mode to automate some kind of write operations..or other kind of operations without asking for HITL in suitable cases" |
| 2. Connectors (029) | Built (the page, the API, the store, delivery) | "create a new tab or page on the UI, so that I can set a kind of mcp or api connector config, to receive critical notifications from the relevant domain agents, as well as make approval for certain actions on the Slack platform" |
| 3. Approving from Slack (030) | Built, **never run against a real Slack workspace** (see [quickstart.md](quickstart.md), "Not verified") | "now a new PR for slack approval pls" (the second half of the request above) |

## Why

Every write waits for a person. For small, internal, additive records (a follow-up comment on a ticket, a note of what a lead said) the card is a click that decides nothing, and a person logging many of them pays for it each time.

The same gate is what stops a poisoned document from steering a real write, so the mode is narrow, off until two people turn it on (the operator, then the person for one message), and falls back to asking whenever it is unsure.

### A tenant's own Slack channel (029)

The support, sales and ops agents already tell a team channel when something needs a human (an escalated ticket, a lead handed off, an incident). That channel was one deployment-wide Slack webhook in `.env`, set by an operator. A tenant could not choose where its own notices go, and nobody could see or change it without a deploy.

### Approving from Slack (030)

A conversation that reaches a write or outward tool stops and waits for a person (constitution Principle II). Today that person must be looking at the web page, the CLI or Telegram. A team that lives in Slack wants the same pause to find them there, show what the agent wants to do, and let them press **Approve** or **Reject**.

A Slack channel is not a person, and an incoming webhook cannot receive a click (specs/029 Part 2, items 1 to 4). This feature adds what those four items said was missing: a Slack app with a bot token, a signed inbound listener, a link from a Slack user to an account, and the button rules Telegram already has (CHANNEL_PATTERNS 92).

It is a client of the chat API through the front door, exactly as the CLI and the Telegram bot are (specs/020): it acts as the account the person linked, and it never reaches the queue or the graph.

## User Scenarios & Testing

### User Story 1 - Routine records are written without a card (Priority: P1)

1. **Given** an operator who named `log_lead_interaction`, **When** a person sends a message with autonomous mode on and the agent logs the lead, **Then** it is written with no pause, and the step says "without asking".
2. **Given** the same message with the mode off, **Then** the turn pauses as before.

### User Story 2 - Everything else still asks (Priority: P1)

1. **Given** autonomous mode, **When** a call is `outward`, or a write the domain or the operator did not name, **Then** the turn pauses, for the whole batch.
2. **Given** a conversation that has made any `outward` call, **When** a listed write follows, in that turn or any later one, **Then** it pauses.
3. **Given** more writes than `MAX_AUTO_APPROVALS_PER_TURN`, **Then** the next one pauses.

### User Story 3 - Nobody gets it who did not ask (Priority: P1)

1. **Given** a message sent with the mode on, **When** the next one is sent with it off, **Then** that turn asks.
2. **Given** an unattended caller, a registered platform's user, `require_approval` or `read_only`, **Then** the flag does nothing.
3. **Given** a paused turn, **When** the operator's list or the code changes before the person answers, **Then** their answer still decides.

### Edge Cases

- No operator setting: the card lists nothing, the web page shows no switch, and `autonomous` does nothing.
- A turn continued after a worker died keeps the decision that was checkpointed.
- A declined `outward` call still ends the mode for that conversation.

### User Story 029-1 - A tenant sets up a Slack channel (P1)
1. **Given** a signed-in person, **When** they open **Connectors**, add a name and a Slack incoming-webhook URL and pick the agents, **Then** the channel is saved, listed with the last four characters of its URL, and never shown the URL again.
2. **Given** a saved channel, **When** they press **Send a test**, **Then** Slack gets one message and the page says whether it arrived, or why not.

### User Story 029-2 - Notices reach it (P1)
1. **Given** a channel that carries the support agent, **When** support escalates a ticket (after the person approved the tool, as always), **Then** the same text the team channel got is posted to that channel.
2. **Given** a channel for another tenant, a disabled one, or one that names other agents, **Then** it gets nothing.
3. **Given** a channel whose webhook is dead, **Then** the others still get the notice, the tool still succeeds, and the failure is counted and alerted.

### User Story 029-3 - Only a Slack address, only the tenant's own (P1)
1. **Given** any URL not on `hooks.slack.com` (look-alike host, `@`, port, query, other scheme), **Then** it is a 422 and nothing is stored.
2. **Given** another tenant's connector id, **Then** update, delete and test answer 404.

### Edge Cases (029)

- `CONNECTORS_ADMINS` names who may change connectors; everyone else reads, and the page is read-only for them. Empty: every signed-in person of the tenant (no role model exists).
- Signed out: the page asks to sign in and asks the API for nothing.
- More than `MAX_CONNECTORS_PER_TENANT`: 409.

### User Story 030-1 - A person links their Slack user to their account (P1)
1. **Given** a person in the workspace, **When** they run `/agent login`, **Then** they get a one-time button to the authorization server's own login page, and after signing in a confirmation page that names both sides ("connect Slack user X to account Y").
2. **Given** that page, **When** they press **Connect**, **Then** the link is saved and they are told in a direct message. Nothing is bound before that press.
3. **Given** a link, **When** they run `/agent logout`, **Then** it is deleted. A refused refresh (a disabled person) deletes it too.

### User Story 030-2 - They are told when something waits (P1)
1. **Given** a linked person whose turn ends at an approval pause, **When** the worker publishes the pause, **Then** a hint reaches the bot, which looks the pause up *as that person* and sends them a direct message: what each tool wants to do and its arguments, with **Approve** and **Reject**.
2. **Given** an unattended turn (autonomous mode), **Then** no hint is sent and nothing is shown: a pause there is declined, never approved.
3. **Given** a hint for a person who is not linked, or not the owner, **Then** nothing is sent.

### User Story 030-3 - They can ask (P1)
1. **Given** `/agent approvals`, **Then** every conversation of theirs that waits is shown the same way (at most five at once, with a count of the rest).
2. **Given** a pause that is already shown, **Then** it is not shown again.

### User Story 030-4 - A click is a decision, once (P1)
1. **Given** a message with buttons, **When** the person it was shown to presses one in time, **Then** the conversation resumes with that decision, the message is rewritten to say what was decided, and the agent's closing words are posted.
2. **Given** anyone else's click, a second click, a click on an expired record or one for another workspace, **Then** the API is not called and nothing changes.
3. **Given** the door refuses the decision (a 4xx, a network failure), **Then** the claim is given back and the buttons come back so the person can click again. A decision the API processed is never repeated.

### Edge Cases (030)

- Slack sends interactivity requests that need an answer in three seconds: the listener acknowledges at once and does the work in the background (a failure is counted and logged, never raised to Slack).
- A request with a bad or missing signature, a timestamp older than five minutes or a body over 500,000 bytes is a 401 and nothing is read from it.
- A request signed for a workspace other than `SLACK_TEAM_ID` is refused.
- A click on an expired approval only says it expired. It never cancels the pause (that would stop a turn that may be running by then).
- Hints are at-most-once (a Redis list, popped): a hint lost to a crash is recovered with `/agent approvals`.

## Requirements

### Functional Requirements

- **FR-001**: `ChatRequest.autonomous` (default false) MUST apply to the turn it was sent with and to no other.
- **FR-002**: A write MAY run without a person only if its domain lists it, the operator names it (`AUTO_APPROVE_TOOLS`, empty by default) and it is `mutating`. A listed tool of another tier MUST stop the graph being built.
- **FR-003**: An `outward` call MUST always ask, and so MUST everything after one in the same conversation.
- **FR-004**: A turn MUST approve at most `MAX_AUTO_APPROVALS_PER_TURN` writes (default 3).
- **FR-005**: The decision MUST be made when the model asks for the calls and checkpointed with them, never recomputed at the gate.
- **FR-006**: Each such write MUST be marked on its step (`tool_start.auto_approved`), logged with the tool and call id, and counted (`agent_auto_approval_total`), with an alert on a burst.
- **FR-007**: `GET /v1/runtime` MUST say which tools an autonomous turn runs without asking here, so a client offers the mode only where it does something.
- **FR-008**: The web page's switch MUST be off on load and in another conversation, MUST name what runs without asking, and the message MUST show it was sent that way.

### Which tools are listed

A tool qualifies only if what it writes stays inside the deployment, only adds, is read back only by a call that asks for it (framed as untrusted data), and is never treated as instructions later.

| Tool | Listed | Why |
|---|---|---|
| `add_ticket_comment` (support) | Yes | A new row on a ticket, read back framed |
| `log_lead_interaction` (sales) | Yes | A new row on a lead, read back framed |
| `schedule_followup` | No | The daily sweep takes its note as the instruction for a draft it posts to the team channel |
| `add_note`, `remember` | No | The knowledge base and memory are brought into later answers unasked |
| `create_ticket` | No | With `escalation_reason` it notifies the team |
| `escalate_to_human`, `handoff_to_human` | No | They notify |
| `resolve_incident`, `mark_lead_lost` | No | They change a record |
| `log_incident` | No | The incident log is shared by every tenant |
| Every `outward` tool | Never | It leaves the deployment |

### Functional Requirements: connectors (029)

*(Numbered on 2026-12-27 from the stories above; 029 had no list.)*

- **029-FR-001** A tenant MUST be able to add, change, turn off, test and remove its own channels, each for the agents it names, or for all when it names none.
- **029-FR-002** The credential MUST be write-only: a list shows its last four characters, and no response, log, metric or error holds it.
- **029-FR-003** Only an address on `hooks.slack.com` MUST be accepted, matched whole, and no redirect followed.
- **029-FR-004** Another tenant's connector MUST read as absent.
- **029-FR-005** A failed delivery MUST NOT fail the tool or the other channels, and MUST be counted.
- **029-FR-006** `CONNECTORS_ADMINS` MUST limit who changes a connector; everyone else reads.
- **029-FR-007** A connector MUST NOT be able to answer a pause: it has no inbound route.

### Functional Requirements: approving from Slack (030)

*(Numbered on 2026-12-27 from the stories and the constitution check; 030 had no list.)*

- **030-FR-001** Only a click by the Slack user the message was shown to, linked to the account that owns the pause, in time and first, MUST approve. Nothing else reaches the API.
- **030-FR-002** A link MUST be made by the person's own sign-in and a confirmation page that names both sides.
- **030-FR-003** A request MUST carry Slack's signature over its exact body, within five minutes, for the one configured workspace.
- **030-FR-004** The bot MUST act as the linked account through the front door, and never reach the queue or the graph.
- **030-FR-005** A hint MUST carry ids only, start nothing and show nothing by itself.
- **030-FR-006** An expired approval MUST only say so; the bot never cancels a pause.
- **030-FR-007** A decision the door refused MUST be possible again; one the API processed MUST NOT be repeated.
- **030-FR-008** What a model wrote MUST be escaped and clipped before it is shown.

## Success Criteria

- **SC-001**: With `AUTO_APPROVE_TOOLS` empty, every test of the approval gate behaves as before.
- **SC-002**: No `outward` call is ever approved without a person.

- **029-SC-001** *(2026-12-27)* No test finds a webhook address in a response, a log line or an error.
- **030-SC-001** *(2026-12-27)* No test makes the bot send a decision that 030-FR-001 forbids.

## Assumptions

- The operator and the person must both turn autonomous mode on; neither alone does.
- No role model existed when connectors were built, so an empty `CONNECTORS_ADMINS` means every signed-in person of the tenant.
- One Slack workspace and one tenant per bot process.

## Accepted risks

Merging accepts these.

- A hostile document, ticket note or lead note could get a comment or a lead note written before anyone sees it: at most the cap, only by these two tools, only on a turn the person switched on. Only an `outward` call ends the mode; what a read brings in, a search of uploaded documents included, does not.
- A comment can land on any ticket of the tenant, because the tool takes a ticket number. The same is true of an approved call today, but today somebody reads the number.
- A lead note written this way is later read, framed as data, by the follow-up sweep when it drafts a message for a follow-up a person approved.
- A person who closes the page during an autonomous turn is not told later what ran unasked: a reloaded conversation shows no steps. The log has it.
- A conversation that reached outside before this release, and whose call has since been summarized away, is not recognised.

## Not built

- The CLI and Telegram cannot ask for it.
- The "without asking" mark is on the live steps only; a reloaded conversation shows no steps.
- No per-person or per-tenant permission: the operator's list applies to every native person of the deployment.

### Connectors (029)

- Not run against a real Slack workspace or a real Postgres (`make test-integration` has no case for the table yet).
- The webhook URL is not encrypted at rest.
- No per-severity filter and no kind but Slack.

### Approving from Slack (030)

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
