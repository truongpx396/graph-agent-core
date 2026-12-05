# Channel patterns: the CLI, Telegram, Paperclip and connectors

Front doors that are clients of the chat API, signed in as a real person (specs/020, 021). Numbers are shared with the other pattern documents ([index](README.md#pattern-numbers)). How they sign in is [ACCESS_PATTERNS.md](ACCESS_PATTERNS.md).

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
- **Nothing here approves anything.** A connector sends text out; it has no inbound route, and an approval still waits for a person in the conversation (constitution Principle II). A Slack button is a different change: it needs the Slack user tied to a person (as Telegram's linking does, 94) and a request signature check, and is specs/029's open work.
- **Tenant first.** Every statement filters on the tenant and the id; another tenant's id is "not found" for update, delete and test. The tenant is the ctx's, never a body field; `domain` is the module's own name, never a tool argument.
- **Gap: who may change one.** This app has no role model, so by default every signed-in person of a tenant may add, change, remove or test a connector (a tenant-wide setting). `CONNECTORS_ADMINS` limits it to named principals; the others read the list and the page is read-only for them (`can_edit`). Every change is logged with the tenant and person (`connector_created`, `connector_updated`, `connector_deleted`).
- **Gap: not encrypted at rest.** The webhook URL is a column in the appdata database, with the exposure of every other credential in it. A key-management step would be its own change.
- **Gap: the two scheduled jobs are not routed.** `ops_digest` and `followup_sweep` still post to the deployment-wide sinks only (they pass no tenant): a digest is the deployment's, and a follow-up draft is not a critical notice. Passing `tenant` is one argument if a tenant wants them.
- **Gap:** Slack only (a kind is one entry in `KINDS`, a branch in the sink and one in the schema's `Literal`; a generic webhook was left out on purpose, it is the SSRF case). No per-severity filter: what the agents already send is what is sent. The cap of `MAX_CONNECTORS_PER_TENANT` is read-then-insert, so two simultaneous creates can pass by one. Not run against a real Slack workspace or a real Postgres.

### 138. A notice names a person, not an id, and says what Slack must not read as markup
A support escalation in the team's Slack channel said `escalated by 2b34e858-4714-49ce-8cd7-2eb71581332d`: the only fact the API had about the person was the user id the front door signs (`sub`), and nobody on the team can read an id. Now it says `escalated by Priya Natarajan (2b34e858)`.
- **The name comes from the front door, once.** Casdoor's `JWT-Standard` token already carries the profile's display name as `name` and the user name as `preferred_username` (read from its source at the tag this repo pins, v4.24.0). `services/authlimit` reads `name`, else `preferred_username`, cleans it (`internal/person`) and signs it into the internal identity as `name`; the API reads it only from that identity (`Identity.name`, then `ctx["claims"]["name"]`). A client's own header is never a name, as it is never a tenant. Header mode and a registered platform's person have none, and the notice says the id as before.
- **It is text for a reader, never a key.** The tenant and `sub` decide everything; a name that is missing, empty, not text or all invisible characters is dropped, not a reason to refuse the request. The ticket row, the lock and every statement still use the id; `person_label` (`app/domains/shared/notice.py`) is only how a notice words it, with a short id after the name so two people called Priya stay apart and the id still finds one in the audit trail.
- **A name is something a person typed, and it ends up in front of other people.** It is made one line (every whitespace becomes a space, so a name cannot start a second line that reads like a status), invisible format characters are dropped (a right-to-left override, a zero-width joiner) and it is cut at 100 characters, which is Casdoor's own limit. Go does this where the name is read and again where it is signed; Python does it again where it is read (`clean_display_name`): the API does not take the door's word for what it may print.
- **Slack reads `&`, `<` and `>` as markup,** so `<!channel>` in a display name, or in a reason a model wrote, pinged the whole channel and `<url|label>` made a link. The sender (`escape_mrkdwn`, in `slack.py`, used by the connector sink and the single-URL path) now escapes the three as Slack documents, `&` first. This also fixes any `<` or `&` that was already in a reason. The sender's own `*bold*` is untouched.
- **The link.** With `PUBLIC_WEB_URL` set, the notice ends with `Open the assistant: <it>`. **Gap:** it opens the web client, not the ticket or the lead: this app has no page that shows one record, so there is nothing to link to. A read-only page for a ticket (an API route, a view, and who in a tenant may read it) is its own change; when it exists, `open_link` is the one place that takes a path.
- **Gap: where the name is kept.** The ctx is part of the graph's state, so the display name is checkpointed with the conversation, as the id was, and goes away with it (deleting the conversation). It is not in the job's log lines (those carry the ids) and not in the ticket or lead rows.
- **Gap:** only the support escalation and the sales hand-off name a person. The ops agent's `post_to_team_channel` posts what the model wrote and names nobody, as before. Not run against a real Casdoor user's token or a real Slack workspace: the claim names were checked against Casdoor's source, and the escaping against Slack's documentation.
