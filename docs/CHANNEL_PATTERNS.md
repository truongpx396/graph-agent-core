# Channel patterns: the CLI, Telegram, Slack, Paperclip and connectors

Front doors that are clients of the chat API, signed in as a real person (specs/020, 021, 030). Numbers are shared with the other pattern documents ([index](README.md#pattern-numbers)). How they sign in is [ACCESS_PATTERNS.md](ACCESS_PATTERNS.md).

| # | Lesson |
|---|---|
| 42 | Telegram channel |
| 89 | Every front door runs its turns on the queue, through the front door |
| 91 | A client that signs in for people must not hold a credential that can create them |
| 92 | A button in a chat approves only when the person it was shown to presses it, once, in time |
| 93 | Acknowledge an update when it is durable, not when it is answered |
| 94 | Linking an account takes the person's own login |
| 131 | A card in another product is an answer only after it is checked |
| 137 | A connector carries notices out; it is never a way in, and its credential is write-only |
| 138 | A notice names a person, not an id, and says what Slack must not read as markup |
| 139 | Slack carries an approval only as the owner's own click, on a request Slack signed |

### 42. Telegram channel
`app/adapters/inbound/channels/telegram/` resolves a stable conversation and person per chat, runs each message as a turn through the front door (89) and collects the events into one reply. It reaches the public internet by design; `TELEGRAM_BOT_TOKEN` is empty by default and `run()` refuses to start without one. Approvals are buttons (92), updates are acknowledged when durable (93), accounts link by the person's own login (94).
- **Bug:** the long-poll `offset` was a local variable, so a restart redelivered every update, each a duplicate turn. It is durable in Redis and saved **after** handling.
- **Bug:** a turn with no text sent no message, which read as the bot ignoring the user; a fallback is substituted.
- **Bug:** neither the bot nor the CLI read the `retry` event, so a rejected or corrected answer and its replacement arrived run together. The bot drops what it had (its one message is edited to the new text); the CLI, which cannot take printed text back, marks where the answer starts over. A new client of the turn stream handles `retry`.

### 89. Every front door runs its turns on the queue, through the front door, and "nobody can answer an approval" is a property of the request
The CLI and Telegram once ran the graph in their own process, a second path that the worker's lock, crash reclaim and dead-letter archive never reached, and then published to the queue with an identity they built, so the door's limits and revocation never applied. Both are now clients of `POST /chat/stream/queued`, `/chat/resume` and `/chat/cancel` through the door (`channels/door.py`); nothing but the API writes to the queue (`test_channels_use_the_door.py` fails the build otherwise).
- **Unattended is a field of the request:** it rides on the job, so it survives a reclaim, and the worker declines a pause instead of forwarding it. The API accepts it from any caller because it can only make a turn stricter.
- **A redelivered update would be a second turn.** The channel sends the update number as `replay_key` (`telegram:<domain>:update:<id>`), claimed for `RESULTS_STREAM_TTL_SECONDS` and given back if the publish fails.
- **A conversation id that names its owner:** a `telegram:` id is claimable only by the caller it names, so each person in a group chat has their own conversation.
- **The CLI cancels on the way out.** Every refusal becomes one `error` event (`channel_door_refusal_total`); when the door is unreachable nothing falls back to the queue. Rollout: workers first.
- **Gaps:** the dedup claim lasts 300 s; `scripts/tools/ops_investigate.py` still builds its own one-shot graph.

### 91. A client that signs in for people must not hold a credential that can create them
The bot has to *be* each Telegram user at the authorization server. An application credential that creates a person on a first message was measured (Casdoor 4.24.0) and is wrong: the client id and secret administer the whole organization, so a leaked bot environment would take over every person in the tenant.
- **Derive, don't store:** a password is `HMAC(TELEGRAM_PERSON_SECRET, tenant, id)`, so a restart gives the same people and the bot keeps nothing per person.
- **Who creates a person:** an operator (`make telegram-person ACTION=add TELEGRAM_ID=<id>`); `TELEGRAM_AUTO_PROVISION` is an opt-in that adds a tenant-wide credential to the bot's environment, so use a tenant of its own.
- **Disabled is final;** a wrong password is never retried (five lock a person). The sign-in is the headless authorization-code flow, because the password grant ignores `resource` and the door refuses its token.
- **Gap:** that password also signs in at the web page and the MCP sign-in, so a leaked secret works as those people anywhere in the tenant.

### 92. A button in a chat approves only when the person it was shown to presses it, once, in time
Five ways Approve / Reject buttons become a hole (Principle II), each a test (`channels/telegram/test_bot.py`):
- **A group chat shows them to everyone:** the record names the Telegram user it was shown for; another tap is refused and the approval stands. The API repeats the check for the signed-in person.
- **A double tap or redelivered callback must not resume twice:** the first tap claims the approval (`SET NX`); a decision the door refused gives the claim back.
- **A late tap must not cancel anything** (it would stop a turn that is running by then), so it only says it expired.
- **An unanswered approval strands the conversation:** the record expires (`TELEGRAM_APPROVAL_TTL_SECONDS`) and the next message cancels the stale pause, waits for that job and resends under a new replay key.
- **Buttons that cannot be shown cannot be answered:** if the keyboard message fails, the pause is cancelled at once.
- `callback_data` is a random token, never the subject. `TELEGRAM_APPROVALS=false` is the old decline-unattended behaviour.
- **Gaps:** expiry is lazy (buttons stay on screen); not run against real Telegram.

### 93. Acknowledge an update when it is durable, not when it is answered
One sequential loop meant one slow turn delayed every chat, `/cancel` could not exist, and a webhook would be redelivered.
- **Both transports only push:** long-polling and the webhook put the update on a Redis list and acknowledge once it is there; `telegram/inbox.py` moves it to a `processing` list and removes it when handled.
- **Parallel across chats, in order within one,** bounded by `TELEGRAM_MAX_CONCURRENT_CHATS`; `/cancel` routes around the chat's queue.
- **Crash-safe, not forever:** in-flight updates return to the front with an attempt counted; past `MAX_ATTEMPTS` (3) one is dropped and counted (alert), so a poison update cannot loop the bot.
- **Webhook:** `X-Telegram-Bot-Api-Secret-Token` compared in constant time (403 otherwise); Redis down is a 503 so Telegram retries; the proxy must NOT require the door's token on `/telegram/*`.
- **Gaps:** one bot process per domain; the webhook was never called by real Telegram.

### 94. Linking an account takes the person's own login, and the bot keeps only what it can afford to lose
`/login` binds a Telegram id to the account the person signs in as, in their own browser; the bot never sees a password.
- **State is single use, short lived and bound to the asking Telegram id.** A confirmation page exists for one attack: someone sends THEIR link to a victim and the attacker's Telegram ends up bound to the victim's account; binding happens only on that button.
- **Only a refresh token is kept, sealed with Fernet (`TELEGRAM_LINK_KEY`).** Each turn refreshes it into a token the door verifies, so a disabled person is cut off at the next refresh. The tenant comes from the token (Principle I). Refreshes of one person are serialized, since a rotating server would otherwise revoke the link.
- `/login` is private-chat only; the pages set `no-store`, no referrer and a locked-down CSP.
- **Gaps:** whoever controls the linked Telegram account acts as the person (SIM swap); `/login` is not rate limited by the bot; losing `TELEGRAM_LINK_KEY` unlinks everyone; refresh-token rotation was not measured against real Casdoor.

### 131. A card in another product is an answer only after it is checked
`integrations/paperclip/` (specs/027) shows a pause as a Paperclip confirmation card and sends the answer back as a registered platform (ACCESS_PATTERNS.md 126). "The card says accepted" is not "the person approved this":
- **Who answered:** only the addressee, and not through an agent: Paperclip lets an agent record a person's reply, and can accept some cards itself. Each is told apart by the resolver fields, not by the status.
- **What they answered:** the card is rebuilt from the pause waiting now and compared. Only the newest card of a pause counts, or an old altered one would raise a new card on every run.
- **Where nobody can be named,** send `unattended` (Paperclip without sign-in calls everyone `local-board`).
- **A card's answer wakes the task again.** If there is nothing to deliver, send nothing: the task sent again would be done twice.
- **Settings that name a tenant or an address are the host operator's,** never the agent's: whoever edits an agent would otherwise choose the tenant.
- **Gap:** whatever runs as the host server's user can read the key and claim any approval. Never run against a real Paperclip.

### 137. A connector carries notices out; it is never a way in, and its credential is write-only
The Connectors page (`web/src/features/connectors/`, `/v1/connectors`, specs/029) lets a tenant send the support, sales and ops agents' critical notices (an escalation, a hand-off, an incident: what already goes to the team channel) to its own Slack channels. The agents do not change: `TeamChannel.post` gains the caller's `tenant` and its own `domain`, and the adapter also posts to each enabled connector that names that domain or none.
- **The server makes the request, so the address is not the caller's to choose.** A webhook URL is accepted only on `https://hooks.slack.com/(services|workflows|triggers)/...`, matched whole (`@`, a port, a query, a look-alike host all fail), and the sender follows no redirect. An allow-listed host is the fix for SSRF here, not a deny-list of private ranges.
- **A credential never comes back.** The list carries `right(secret, 4)`; an update without a URL keeps the stored one; no log line, metric label, error or response holds it (a failure is a status or an exception class). `DeliveryError` is written to be shown to a person.
- **Still a pivot send.** It never raises, each connector is its own try (one dead webhook does not keep the next from the notice), and a failure counts in `agent_team_channel_notify_total{sink="connector",outcome="error"}`, which `TeamChannelNotifyFailing` already alerts on. The write the notice follows has committed.
- **Nothing here approves anything.** A connector sends text out; it has no inbound route, and an approval still waits for a person in the conversation (constitution Principle II). A Slack button is a different channel with its own rules: the bot of pattern 139 (specs/030), which ties a Slack user to a person and checks Slack's signature.
- **Tenant first.** Every statement filters on the tenant and the id; another tenant's id is "not found" for update, delete and test. The tenant is the ctx's, never a body field; `domain` is the module's own name, never a tool argument.
- **Gap: who may change one.** This app has no role model, so by default every signed-in person of a tenant may add, change, remove or test a connector (a tenant-wide setting). `CONNECTORS_ADMINS` limits it to named principals; the others read the list and the page is read-only for them (`can_edit`). Every change is logged with the tenant and person (`connector_created`, `connector_updated`, `connector_deleted`).
- **Gap: not encrypted at rest.** The webhook URL is a column in the appdata database, with the exposure of every other credential in it. A key-management step would be its own change.
- **Gap: the two scheduled jobs are not routed.** `ops_digest` and `followup_sweep` still post to the deployment-wide sinks only (they pass no tenant): a digest is the deployment's, and a follow-up draft is not a critical notice. Passing `tenant` is one argument if a tenant wants them.
- **Gap:** Slack only (a kind is one entry in `KINDS`, a branch in the sink and one in the schema's `Literal`; a generic webhook was left out on purpose, it is the SSRF case). No per-severity filter: what the agents already send is what is sent. The cap of `MAX_CONNECTORS_PER_TENANT` is read-then-insert, so two simultaneous creates can pass by one. Not run against a real Slack workspace or a real Postgres.

### 138. A notice names a person, not an id, and says what Slack must not read as markup
A support escalation in the team's Slack channel said `escalated by 2b34e858-4714-49ce-8cd7-2eb71581332d`: the only fact the API had about the person was the user id the front door signs (`sub`), and nobody on the team can read an id. Now it says `escalated by Priya Natarajan (2b34e858)`.
- **The name comes from the front door, once.** Casdoor's `JWT-Standard` token already carries the profile's display name as `name` and the user name as `preferred_username` (read from its source at the tag this repo pins, v4.24.0). `services/authlimit` reads `displayName` (the chat API's `JWT-Custom` token, which carries roles; there `name` is the login name), else `name`, else `preferred_username`, cleans it (`internal/person`) and signs it into the internal identity as `name`; the API reads it only from that identity (`Identity.name`, then `ctx["claims"]["name"]`). A client's own header is never a name, as it is never a tenant. Header mode and a registered platform's person have none, and the notice says the id as before.
- **It is text for a reader, never a key.** The tenant and `sub` decide everything; a name that is missing, empty, not text or all invisible characters is dropped, not a reason to refuse the request. The ticket row, the lock and every statement still use the id; `person_label` (`app/domains/shared/notice.py`) is only how a notice words it, with a short id after the name so two people called Priya stay apart and the id still finds one in the audit trail.
- **A name is something a person typed, and it ends up in front of other people.** It is made one line (every whitespace becomes a space, so a name cannot start a second line that reads like a status), invisible format characters are dropped (a right-to-left override, a zero-width joiner) and it is cut at 100 characters, which is Casdoor's own limit. Go does this where the name is read and again where it is signed; Python does it again where it is read (`clean_display_name`): the API does not take the door's word for what it may print.
- **Slack reads `&`, `<` and `>` as markup,** so `<!channel>` in a display name, or in a reason a model wrote, pinged the whole channel and `<url|label>` made a link. The sender (`escape_mrkdwn`, in `app/core/slack_text.py` so the Slack bot of pattern 139 uses it too, and used by the connector sink and the single-URL path) now escapes the three as Slack documents, `&` first. This also fixes any `<` or `&` that was already in a reason. The sender's own `*bold*` is untouched.
- **The link.** With `PUBLIC_WEB_URL` set, the notice ends with `Open the assistant: <it>`. **Gap:** it opens the web client, not the ticket or the lead: this app has no page that shows one record, so there is nothing to link to. A read-only page for a ticket (an API route, a view, and who in a tenant may read it) is its own change; when it exists, `open_link` is the one place that takes a path.
- **Gap: where the name is kept.** The ctx is part of the graph's state, so the display name is checkpointed with the conversation, as the id was, and goes away with it (deleting the conversation). It is not in the job's log lines (those carry the ids) and not in the ticket or lead rows.
- **Gap:** only the support escalation and the sales hand-off name a person. The ops agent's `post_to_team_channel` posts what the model wrote and names nobody, as before. Not run against a real Casdoor user's token or a real Slack workspace: the claim names were checked against Casdoor's source, and the escaping against Slack's documentation.

### 139. Slack carries an approval only as the owner's own click, on a request Slack signed
A team that lives in Slack wanted the pause to find them there. Telegram's rules (92 to 94) were the model; what is new is that Slack, not the person, calls the bot, so the request itself has to be proved before anything in it is read (specs/030; `app/adapters/inbound/channels/slack/`).
- **The request is checked before it is read.** `X-Slack-Signature` is `v0=` and the HMAC-SHA256 of `v0:<timestamp>:<raw body>` under `SLACK_SIGNING_SECRET`, compared in constant time over the **raw** bytes (a parsed and re-encoded body would not match), with a five-minute window (a captured request cannot be replayed later). An empty secret verifies nothing. A bad or missing signature, a stale timestamp or a body over 500,000 bytes is a 401 and the body is never parsed. A request signed for another workspace than `SLACK_TEAM_ID` is refused.
- **Slack cannot carry the front door's token,** so `/slack/commands` and `/slack/interactivity` are routed by Caddy straight to the bot, charged to the caller's address (`address_limit webhook`), and the link pages under `signin`; the signature is their authentication. Slack wants an answer in three seconds, so the listener acknowledges at once and does the work in the background; a failure there is counted and logged, never raised to Slack.
- **A click approves only when the person it was shown to makes it, once, in time** (92, in Slack's words). The button's value is a random token with no subject; the record names the Slack user it was shown for and the account it acts as. In order, a click is dropped before the API sees it when it is not a button of ours, has no live record (expired: it only says so, it never cancels the pause), is by another Slack user, or is not the first (`SET NX` claim). The API repeats the owner check for the signed-in account and `approval_id` makes a duplicate resume harmless (`approval_superseded`). A decision the door refused gives the claim back and the buttons return; one the API processed is never repeated.
- **A message is a direct message to the owner,** never a channel: a channel would show a pause to people who cannot decide it. At most five are posted for one `/agent approvals`, with a count of the rest.
- **Linking is Telegram's (94) with Slack's identity.** `/agent login` gives a one-time button to the authorization server's own login, then a confirmation page that names both sides; the Slack user is bound only when the person presses **Connect** there (the attack is the same: someone sends their link to a victim). Only a refresh token is kept, sealed with Fernet (`SLACK_LINK_KEY`); each turn refreshes it into a token the door verifies, so a disabled person is cut off at the next refresh and a refused refresh deletes the link. The tenant is the token's; a link that names another tenant than `SLACK_TENANT` is refused.
- **The worker tells the bot, and the bot looks.** When a worker ends an attended turn at an approval it pushes a hint (tenant, principal, thread, domain: no text, no arguments) to a per-tenant Redis list (`approval:hints:{tenant}`, bounded to 500, expiring in an hour; the port is `approval_hints`, the mechanics in `app/platform/approval_hints.py` because an inbound adapter may not import an outbound one). The bot pops it, fetches the pause **as that person** through the door and shows it. A hint creates no approval and starts no turn: if it is forged, lost or late, the worst case is a message that is not sent. An unattended turn sends none: nobody can answer it.
- **What a pause says is escaped and clipped** (138: `& < >`, 3,000 characters), so an argument a model wrote cannot ping a channel or build a link inside an approval. `approval_text.render` is shared with Telegram so both say the same thing.
- **Gaps:**
  - one workspace and one tenant per bot process, set by the operator (not self-service on the Connectors page);
  - hints are at-most-once (`/agent approvals` finds a lost one);
  - a crash after a claim blocks a re-click for up to 10 minutes (its TTL);
  - whoever controls a linked Slack account acts as the person (as 94);
  - the person is the token's `sub`, which is authlimit's default principal claim, and the hint's principal must equal it;
  - no header mode (`AUTH_MODE=identity` only);
  - the link code is a near copy of Telegram's: extract it when a third channel needs it;
  - expiry is lazy (buttons stay on screen);
  - no on/off flag (running the process is the switch; the worker writes hints either way);
  - Socket Mode is not built.
- **Not verified:** never run against a real Slack workspace. Slack's signature page does not say whether a button click is signed the same way as a slash command (assumed), nor how it retries; whether a direct message needs App Home's Messages tab; refresh-token rotation against a real Casdoor; the containers were not built.

### 161. A notice is kept where the team looks, marked by how much it matters, and leads to what it is about
The mail watcher's alerts went to the team channel and nowhere else: a team without Slack, or one reading the web client, never saw "held back: auth_failed". A run waiting said "open it in the web client" without saying where (specs/034, Part 4).
- **One more sink, not a new path.** `TeamChannel.post` keeps every post that names a tenant in `team_notices` (`app/ports/outbound/notices.py`, `postgres-init/36-team-notices.sql`), so the watcher's alerts and digest, a system run waiting or cancelled, an escalation, a handoff and an incident are all notices, and a later kind needs no change. Like the other sinks it never raises; a failure counts in `agent_team_channel_notify_total{sink="notices"}`, which `TeamChannelNotifyFailing` already alerts on. A post with no tenant (the deployment's scheduled jobs) is not kept: nobody could be shown it.
- **Severity is the caller's word, and only two.** `info` or `critical`. The watcher calls a held-back message critical, and the digest of a pass that could not do its work (the inbox unread, the sign-in or a start refused). Slack shows a critical one first with a marker; the local log line says `[critical]`; the web client lists them first. Nothing else decides it, so a model cannot make its post critical.
- **The way to it.** A post about a conversation passes its `thread_id`; with `PUBLIC_WEB_URL` set, Slack and the connectors get `Open the conversation: <web>/#/c/<domain>/<thread>` (pattern 162), which replaces "open the web client" with the run itself.
- **Who reads them** (`GET /v1/notices`, `app/agent/runtime/notices.py`): a person who holds a reader or approver role in a domain the operator shared (`SHARED_SESSION_DOMAINS`) or opened to system runs (`SYSTEM_RUN_DOMAINS`) reads that domain's and the tenant's own (no domain). Anyone else reads none, the same default-deny as the shared conversations (ACCESS_PATTERNS.md 140 to 142). The tenant is in every statement.
- **Kept 30 days.** The cleanup rides on the write, so no job has to remember it.
- **Gaps:**
  - a notice from a domain tool (an escalation, a handoff, an incident) links no conversation, since a tool's context does not carry its thread;
  - a run waiting is `info` even when its event was a suspected attack, because the pause does not read the run's labels (the row's tag says it);
  - a person's own escalation in a domain that is not shared is kept but shown to nobody;
  - a tenant that stops posting keeps its old rows until its next post;
  - the statements are proved by shape only, and nothing was sent to a real Slack workspace.

### 162. What asks for the person is a page in the header, and what a pipeline started is kept apart
With system runs, the conversation list mixed a person's own chats with runs a pipeline started, and "Needs you" sat under the domain's brief. A run looked like any chat, and a suspected attack looked like a routine one (specs/034, Part 4; `web/src/features/sessions/`).
- **What asks for the person is in the header,** beside Chat and Connectors: Needs you (the pauses this person may answer, with their count) and Notices (pattern 161, with the count not yet seen, red when one is critical), `#/needs-you` and `#/notices` (`web/src/app/view.ts`). In the sidebar they took the room the domain and the conversations need, and grew with every run (specs/034, Part 5). Choosing a pause or a notice's conversation shows the chat. The app reads both once (`useInbox`), so the counts and the browser notification for a new pause work on every page.
- **The sidebar is the domain and the conversations:** the domain and its brief, then System runs, then the person's conversations. A list with nothing in it is not shown.
- **A system run is the server's word,** never the client's guess: a session says `system_run` when its id has the prefix only the system-run route derives (`sysrun:`, specs/032). The runs come from every domain the person may open, the waiting ones first, then the stopped ones (RUNTIME_PATTERNS.md 163: "Stopped: timed out" in red, and a note in the open conversation saying who can continue it), then suspected attacks, and they no longer appear among the conversations.
- **A run's opening is shown as what it is.** The first message of a run is the server's instruction to the agent ("System run: find the … skill with skill_search …"); shown as a user's bubble it read as if someone had typed it. The transcript route reads it back (`parse_first_message`, only on a `sysrun:` thread and only in the exact form the route builds, labels from the vocabulary) and returns a `system` line with `origin: "system_run"`, which the client shows as a card: started by the pipeline, the playbook, the item and its flags in words.
- **Tags come from the closed vocabulary only** (`labels`, written once when the run is created, `postgres-init/35-chat-sessions-labels.sql`). `suspected_attack` is red, `urgent` amber, the rest outlined, and `routine` is not shown; each says what it means on hover. No sender text reaches a row. A label this client does not know is shown in its own words, since the vocabulary only grows.
- **A conversation has an address,** `#/c/<domain>/<thread>`, what a Slack notice links to. It is followed once the person's list and the domains are known, then cleared, so the back button and a reload do not open it again; it is kept in session storage across a sign-in. An unknown domain is ignored. A conversation not in the person's list opens read-only on screen: the server, not the client, decides what they may do.
- **The lists are read every minute,** as the approvals were: a pipeline starts a run without anything on the page asking.
- **Gaps:**
  - the shared list is capped (`SHARED_LIST_LIMIT`), so an old run can drop off it;
  - there is no filter by tag;
  - a run's tags are its event's, and a later reply does not change them;
  - "seen" is per browser and keyed by the workspace's tenant and person;
  - checked in jsdom by the web client's tests, and in a real browser only as the pull request says (the header pages not yet).

### 166. A playbook's steps are shown beside the context ring, with what the tool calls show of each
A person watching a run could not tell which of its playbook's steps were done, which were missed, and what was left; the run in pattern 164 (RETRIEVAL_AND_MODEL_PATTERNS.md) followed another playbook altogether and nothing on the page said so (specs/034, Part 6).
- **The steps are the skill's own numbered list,** read from the SKILL.md on disk (`runtime/playbook.py::playbook_steps`): an item runs on through its indented lines, a paragraph at the margin ends the list, and its title is its bold lead or its first sentence. A step's tools are the ones it names in backticks that the domain has (`hostile` and `ticket-researcher` are words, not tools). Every playbook on disk must give at least two steps (`tests/agent/runtime/test_playbook_progress.py`).
- **Which playbook:** a system run's own, from its opening, even when the agent loaded another (`loaded: false`, `also_loaded`: the panel says so, in amber); otherwise the last skill the conversation loaded, counted from the turn that loaded it.
- **A step is done only when a tool it names RAN.** A call answered without running (declined by a person, cancelled by a stop, refused by a guard) carries `NOT_RUN` as its artifact (`messages.reject_tool_calls`, never sent to the model), and a failed call is not done either. `waiting`: one of its tools is in the pause; `declined`: a person said no; `skipped`: the turn ended and none ran; `todo`: not yet; `untracked`: it names no tool, because the app sees calls, not judgment. `skipped` is not proof a step was ignored: a draft reply needs no tool, and a playbook's alternatives ("comment on the tracked ticket, else open one") are one step.
- **`GET /chat/sessions/{thread_id}/steps`**, behind the transcript's boundary, returns titles and tool names from disk and nothing anyone wrote in the conversation. The web client's button beside the context ring (`#stepsButton`, "done/tracked", amber when a step was skipped or declined or another playbook was loaded) opens the list; it is read again every four seconds while a turn streams on the page and when one settles. A reader of a team conversation has it beside the read-only note.
- **Gaps:** what a subagent did is its `run_subagent` call, not the tools it used; a step that names a tool only to say not to use it (`list_my_tickets` in the complaint playbook) is done if the model used it anyway; a playbook whose list is not numbered at the margin shows nothing to track; only the last loaded skill of a chat is shown.
