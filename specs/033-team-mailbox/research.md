# Research: The Team Mailbox, Its Scenarios and Notices, and the Playbook Board

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

## Research: what the mailbox rests on, and what could not be checked

### 1. Gmail, from Google's own pages (read 2026-12-07)

- **Reading new mail after a point:** `users.history.list` with `startHistoryId` and `historyTypes=messageAdded`. The id comes from a previous list response (or a message's `historyId`); with no stored id, `users.getProfile` gives the current one. Paging is by `nextPageToken`, and no `nextPageToken` means the response's `historyId` is the next cursor.
- **A lost cursor:** a `startHistoryId` that is invalid or out of the available range answers **404**, and the guide says to run a full sync. A history id is "typically valid for at least a week, but in some rare circumstances may be valid for only a few hours", so the cursor is treated as perishable: on a 404 the watcher lists messages newer than the last one it saw (`messages.list` with `q=after:<epoch>`), and the unique row key makes the overlap harmless.
- **A message:** `users.messages.get` with `format=full` returns `payload.headers` (name/value), nested `payload.parts`, and `body.data` as base64url; an attachment's content is behind an `attachmentId` and is never fetched here.
- **The token:** the standard OAuth refresh grant at `oauth2.googleapis.com/token`, scope `https://www.googleapis.com/auth/gmail.readonly`.
- **What the pages did not say:** the exact text of `Authentication-Results` (the header that carries SPF, DKIM and DMARC verdicts). The parser reads `spf=`, `dkim=` and `dmarc=` tolerantly and treats a missing header as **unknown, not failed**; its real format on a real account was not measured (see the spec's "Not verified").

Sources: Google for Developers, "Method: users.history.list", "Synchronize clients with Gmail", "Method: users.messages.get".

### 2. Why the body is stored

The alternative is that the agent's tool asks Gmail for the body at the time. That puts a mailbox credential in every worker and in the API's environment, and a prompt-injected turn is then one tool bug away from the whole mailbox. Storing a bounded plain-text body puts the credential in one short-lived job and gives the tool a tenant-scoped SQL read. The price is retention: `MAIL_RETENTION_DAYS` and a bounded delete at the end of each pass. Attachments are only named.

### 3. Why a tools-free model call, and what a label set would change

A label set (`POST /v1/decide`, specs/015) embeds the text and picks the nearest of a few reviewed examples' centres. It cannot follow an instruction in the text, which is the property a mail classifier most wants. It also needs a labelled dataset, a calibrated cutoff per serving model, and it reads topics, not "this one is urgent". The model call, with no tool and a closed answer, does both; an attacker who steers it can only change which of three routes the message takes, and each route still ends at the approval gate. The label set is the better *first* line for the category and worth a `make model-eval KIND=classifier` comparison once there are real messages to label; none were available here, and the spec leaves it open instead of guessing.

### 4. Why the watcher signs in each run

specs/032 measured that a client-credentials token and the password grant are both refused at the door, and that only the authorization-code flow with `resource`, and then the refresh grant, carry the right audience and the roles. The first design stored the refresh token and replaced it on each use. `app/adapters/inbound/channels/oauth.py` already does the authorization-code flow **headlessly** for Telegram's development people (`password_sign_in`): it posts the user's credentials where the login page would and exchanges the code. A cron job that runs every few hours needs one token per run, so it signs in once per run and stores nothing. The cost is that a password (the service user's) sits in the job's environment instead of a refresh token; both are a secret whose reach is "start runs in this tenant" (the role holds no approver right, and `runner_is_approver` refuses a role that does). The lockout risk (five wrong passwords) is bounded by never retrying a refused sign-in within a run and by alerting on it.

### 5. What the sources did not say

- Whether Gmail's `Authentication-Results` is present on every received message, and what a forwarded message carries.
- How many messages a busy shared inbox produces per hour; `MAIL_WATCH_MAX_PER_RUN` is a guess.
- Whether a model of the size the dev gateway serves classifies mail reliably; the classifier's closed vocabulary limits what an error costs, and nothing here measures how often it is wrong.

## Scenarios, the demo and notices (034)

*(Written on 2026-12-27; every entry is a decision the 034 spec states in the part named.)*

### 034-R1. Are test emails code or data?

**Decision**: data, one file for each email with what it should cause. **Rationale**: the replay in CI and the demo read the same files. **Evidence**: Part 1.

### 034-R2. How does the demo get mail without Gmail?

**Decision**: Mailpit behind the same read-only port, refused outside development. **Trade**: it has no threads and no Sent folder, so both are derived. **Evidence**: Part 3.

### 034-R3. An organization of its own for the demo?

**Decision**: no longer; its people live in `ecorp`. **Rationale**: people of another organization could not read the data the runs need. **Consequence**: the reset must recognise what the demo made. **Evidence**: Parts 3 and 5.

### 034-R4. Where does a mail's subject appear?

**Decision**: added when a list or card is read, for a person who may read the mail. **Alternatives considered**: the run's title, which every reader of the conversation sees; the notice's row, which also goes to Slack.
**Evidence**: Part 8.

### 034-R5. Can a demo rewind a message?

**Decision**: no; retrying is sending again. **Rationale**: a habit that would be unsafe on the real watcher. **Evidence**: Part 3.

## The board, the gate and the guard (037)

### Decisions, and what was rejected

| Question | Chosen | Rejected, and why |
|---|---|---|
| How a rule is enforced | A `PlaybookGate` the batch guard asks, before the approval | A line in the prompt: it was there and was talked past. A check at the approval card: a person is already looking at it, and a card does not show the reasoning |
| What the gate reads | The arguments of a call that **ran** (not declined, refused or failed) | The model's prose: "Unconfirmed" was on the page and the write came anyway |
| Can the gate know the verdict is true | **No**, and it says so | Claiming it does. What it removes is the *quiet* way to be wrong: a write needs an explicit, visible, recorded claim first, and the board lists it |
| Where the verdict lives | A read-only tool `record_verdict` with a closed enum | A new graph state field: a domain may not import the graph, and a tool needs no state to be read back from the conversation |
| Who may declare a gate | The domain (`AgentManifest.playbook_gates`), naming a playbook that exists (a test) | A table in the graph: it would hold a domain's playbook names |
| What a gate may do | Only refuse a call | Approve one. A gate that could approve would be a second path around Principle II |
| Conditional steps | A `when:` map in the SKILL.md frontmatter, step number to words | Guessing from the text ("only when ..."): fragile, and not shown to a person |
| What "done" means | Per tool: `ran`, plus the calls that ran and what each was about | A step-level "done": it counted *any one* of a step's tools, so a step with two tools was done after one |
| Claim detection | Regexes per tool, per clause, skipping reports of someone else's action ("the sender says they opened a ticket"), refusals, plans and conditions | A model call: slow, metered, and one more thing to be wrong. A miss costs nothing (today's answer stands) |
| Scenario expectations | Data (`calls`) beside the prose | Parsing `writes:`: prose is for people |
