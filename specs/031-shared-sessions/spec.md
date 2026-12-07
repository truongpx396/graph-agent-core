# Feature Specification: shared team conversations, with reader and approver roles

**Feature Branch**: `feat/shared-sessions-approver-roles`

**Created**: 2026-12-06

**Status**: Built, **awaiting the maintainer's sign-off**: it amends constitution Principle II (3.0.0 to 4.0.0), and merging the pull request is that sign-off (the same rule as [specs/028](../028-autonomous-mode/spec.md)). The role claim was **never read from a real Casdoor token** and the Postgres statements never ran against a real Postgres here (see "Not verified"). It is part 1 of 3: [specs/032](../032-system-runs/spec.md) lets a pipeline start a conversation the team answers (and moves the sharing flag to the conversation), and specs/033 (not yet written) is the team mailbox that uses both.

**Input**: "how about the sessions can be kind of share or open for relevant teammates as it's act on teammails, but the approval can only be doned by just some admin or designated users?", then "2 PR for all pls (including proper spec, and good lessons learned for claude co-work and other source ...etc..too, and on/off config that we control whether non-approval, readers can continue the turn or just read-only for them, and for this version all approvers can continue the turn, and that should be properly checked against kind of role claim or rolebase or attribute based permission access control style)".

The research behind the decisions, with sources and what each source does and does not say, is [research.md](research.md).

## Why

A conversation is its owner's: the store scopes it to tenant, person and domain, and a request for anyone else's is the same 404 as an unknown one. That is right for a person's own assistant and wrong for a **team's** conversation, where the work belongs to the team: a shared mailbox, an on-call channel, a weekly review that several people follow. There the second person cannot even read what happened, and the pause waits for the one person who started it, who may be asleep, on leave or gone.

Cowork's answer is that a session cannot be shared (only its artifacts can; research.md, finding 6). That is the safe default, and it is this feature's default too: nothing is shared until an operator names a domain and a role. When an operator does, the people who hold those roles can open the team's conversations, and the ones who hold an approver role can carry them on and answer their pauses.

The access rule is the point, not the sharing. It is written as role-based access (what a role may do) over attributes (the caller's tenant and owner, the conversation's domain, the operator's switches), in **one pure default-deny function** that the whole API calls, so the question "may this person do this to that conversation?" has one answer and one test.

## What is and is not shared

| | |
|---|---|
| **Unit of sharing** | A **domain**, named by the operator (`SHARED_SESSION_DOMAINS`). Every conversation in it is the team's. Not a single conversation: there is no per-conversation access list. (Specs/032 adds one flag, set only when a system run creates a conversation, for a domain where people also chat privately.) |
| **Who** | People of the **same tenant** with a role the operator named, **for every shared domain or for one** (`inbox=mail-lead,ops=oncall`: each team answers for its own domain). A tenant boundary is never crossed (Principle I). |
| **Where the role comes from** | The verified sign-in token's `roles` claim, read by authlimit (`AUTHLIMIT_ROLES_CLAIM`, default `roles`) and signed into the 30-second internal identity. Never a header, a body field, a tool argument or a message. |
| **Not shared** | A registered platform's users (specs/026), header mode (a development setting that carries no roles), the Slack and Telegram bots (they carry an approval to its owner and to nobody else), and any domain the operator did not name. |

## The rule

Actions: `read`, `send`, `resume` (answer a pause), `cancel`, `delete`.

| Caller | read | send | resume | cancel | delete |
|---|---|---|---|---|---|
| The conversation's owner | yes | yes | yes | yes | yes |
| **Approver** role | yes | yes | **yes** | **yes** | no |
| **Reader** role | yes | only if `SHARED_SESSION_READERS_CAN_CONTINUE` | no | no | no |
| Any other person of the tenant | no | no | no | no | no |
| A person of another tenant | no | no | no | no | no |

Default-deny: a domain not named, a role not matched exactly, an empty id, a missing claim or a tenant mismatch is a refusal. A person holding both roles is an approver. **The switch widens `send` for a reader and nothing else**: no setting lets a reader answer, cancel or delete. The owner is the owner in every domain, shared or not.

A refusal is the **same 404** as an unknown conversation: it does not say that the conversation exists, who owns it, or which role was missing.

## User stories

### User Story 1 - An operator turns sharing on for one domain (P1)
1. **Given** no settings, **Then** nothing is shared: every route behaves exactly as before and every existing test passes unchanged.
2. **Given** `SHARED_SESSION_DOMAINS=inbox` and no role, or a role and no domain, **Then** nothing is shared either (a half-written setting fails closed).
3. **Given** a domain and a role, **Then** people of that tenant who hold the role see the domain's conversations when they ask for them (`?shared=true`), and conversations in any other domain stay private.
4. **Given** `inbox=mail-lead,ops=oncall`, **Then** the mail lead answers in `inbox` and opens nothing in `ops`, and the reverse. A role listed bare counts in every shared domain, and one named for a domain adds to it. A domain that is listed but has no role named for it is not shared.

### User Story 2 - A reader reads (P1)
1. **Given** a reader, **When** they open a team conversation, **Then** they see the transcript, the pending approval's card and the context, each message marked with who wrote it.
2. **Given** the switch off (the default), **When** they send a message, answer a pause, stop a turn or delete the conversation, **Then** each is the same 404, and nothing is queued, marked or logged as an answer.
3. **Given** the switch on, **When** they send a message, **Then** it runs as them. **When** they try to answer, stop or delete, **Then** it is still refused.

### User Story 3 - An approver carries it on (P1)
1. **Given** an approver, **When** they send a message in a team conversation, **Then** the turn runs as the approver (their tenant, person and roles) and the conversation's owner does not change.
2. **Given** a conversation paused for approval, **When** the approver answers, **Then** it resumes, and the log line `approval_answered` carries the tenant, the person, the thread, the approval id and `basis=approver`.
3. **Given** the same pause answered by its owner, **Then** the line says `basis=owner`.
4. **Given** an approver, **When** they ask for the lists with `?shared=true`, **Then** the team's pauses appear in what needs them, and a reader's list of the same carries none (they are not asked to answer).

### User Story 4 - What a page shows (P2)
1. The sessions list marks a team conversation, and says whether the caller may send and answer in it.
2. A reader's composer is replaced by one line saying they can read it and who can continue it; a person who may write but not answer is not told to answer a card they cannot see.
3. Each user message in a team conversation names its author.

## Two real-world scenarios

The agent that works a team's mailbox is specs/033 (not yet written); what this feature gives it is the **who**, and [specs/032](../032-system-runs/spec.md) the way a pipeline starts a run (the scenarios say an `inbox` conversation as an example: in the built design the conversation lives in the domain that owns the work, support, ops or sales, not in a domain of its own). These are the two cases the design was checked against. The roles `team-approver` and `team-reader` are examples; the operator names her own.

### Scenario A: the 9 a.m. checkout report (an approver acts, a reader follows)

A customer writes that checkout has failed since nine. The mailbox watcher (033) stores the mail and its classification, and posts to the team channel. Maya (approver) opens the team's `inbox` conversation and asks the agent to handle it. The agent follows one ordered skill:

1. read the mail; 2. count similar reports in the last 24 hours from the triage table; 3. search the knowledge base (read-only specialist); 4. search the web for the payment provider's status page (outward: it asks); 5. weigh the evidence; 6. propose a team post and a drafted acknowledgement as **one batch** (outward: it asks); 7. summarize.

- **Given** step 4 or 6 pauses, **Then** Maya, not the conversation's owner, answers it (`basis=approver`), and the line is logged with her tenant and id.
- **Given** Tom (reader) opens the same conversation during the incident, **Then** he reads every step and sees the pause card's text, cannot approve, reject or stop it, and sees "A request in it is waiting for an approver" instead of a message box (switch off).
- **Given** Sam holds no role, **Then** the conversation does not exist for him.
- **Acceptance already held by this PR's tests:** the three callers' answers on every route, the log line's basis, the 404 for everyone else, and that nothing is queued for a refused call (`tests/adapters/inbound/api/test_shared_session_routes.py`).
- **Built in 033, not here:** the skill's ordered steps (ten, in ops, `mail-incident-report`; specs/033 "Scenario A" says where it differs from this sketch) and a scripted-model check of the machinery (`tests/domains/ops/test_mail_incident_scenario.py`). A check that a real model followed every step was not run.

### Scenario B: the weekly mailbox review (long-running, delegation, one pause at the end)

Every Monday an approver asks for the review. The agent follows a longer skill (about twelve steps): read the week's rows; group them; list repeated senders and mail unanswered over 48 hours; run two or three read-only specialists in parallel for the sender histories; search the web for one unknown sender; draft the summary; ask to post it to the team channel; record the open follow-ups.

- **Given** the turn runs for several minutes, **When** a reader opens the conversation, **Then** they read the transcript as it stands and nothing they do disturbs the turn (a reader's `send` is refused while the switch is off; with it on, a message sent to a thread whose turn is still running is handled as before this feature, which was not changed and was not tested for two different people).
- **Given** the turn pauses once at the end, **Then** any approver can answer it, so the review does not wait for the one person who started it.
- **Built in 033, not here:** the skill (twelve steps, `mail-weekly-review`), the specialists (`mail-sender-researcher` and the existing `metrics-researcher`) and a scripted-model check of the machinery (`tests/domains/ops/test_mail_weekly_review_scenario.py`); specs/033 "Scenario B" says where it differs from this sketch (no "unanswered over 48 hours": the mailbox is read-only). A check that a real model followed the steps was not run.

## Edge cases
- A teammate's turn marks the **owner's** row (`approval_waiting`), not their own, in a shared domain; otherwise the pause would be missing from every list.
- A thread id that does not exist, one in another domain, one of another tenant and one the caller may not open are all the same 404.
- The `telegram:` thread-id namespace stays the caller's own in a shared domain: a role cannot squat or read a chat conversation.
- Roles are matched **exactly** (`Mail-Approver`, a trailing space and a prefix do not match). A name is plain ASCII (`[A-Za-z0-9][A-Za-z0-9._:-]*`, 64 characters), and at most 32 are carried; anything else is dropped, in Go and again in Python.
- A Casdoor role object is accepted only when its `owner` is the token's tenant and it is enabled; a plain string is accepted as written.
- A role change takes effect at the person's **next token** (up to the token's lifetime). The revocation list is the only way to cut a person off sooner.
- `GET /chat/sessions?shared=true` and `GET /chat/approvals?shared=true` are opt-in, so the CLI, Telegram and Slack see exactly what they saw before.
- The lists are bounded (`SHARED_LIST_LIMIT`, 100) and indexed (`chat_sessions_tenant_domain_idx`).

## Requirements

- **FR-001** One pure function decides every shared-conversation access; no route, node or adapter re-derives it.
- **FR-002** Roles come only from the verified token; the client's own `X-Roles` is never read, in either service.
- **FR-003** Default-deny: unset, half-set, unknown or malformed means refused.
- **FR-004** A refusal is indistinguishable from an unknown conversation, and a refused call queues, reads, marks and logs-as-answered nothing.
- **FR-005** Only an approver answers a pause or cancels a turn; only the owner deletes.
- **FR-006** Every answer is logged with tenant, person, thread, approval id and basis; every access a role allowed or refused is counted (`agent_session_access_total{action,basis,outcome}`).
- **FR-007** The switch (`SHARED_SESSION_READERS_CAN_CONTINUE`, default off) gives a reader `send` and nothing else.
- **FR-008** With no setting, behaviour and responses are unchanged (the API contract grows by optional fields only).

## Constitution check

- **I, tenant isolation:** unchanged for tenants. The lookup is scoped to the caller's own tenant, so another company's approver reaches no thread of this one; `decide` refuses a tenant mismatch a second time. The one exception to "for personal data, owner" is the shared domain, which Principle II now names.
- **II, approval (non-negotiable, amended to 4.0.0):** the answer to a pause may now come from an approver of a shared conversation, **as a person**: the role is the token's, the decision is one pure function, a reader never answers, the answer is logged with its basis, and the bots stay owner-only. A platform's user and an unattended caller never hold a role. **This widens who may answer, so it is a MAJOR amendment under the constitution's own rule, and merging this PR is the maintainer's sign-off.** Autonomous mode is untouched: a teammate's answer is no autonomous approval.
- **III, typed tools:** unchanged. No tool is added.
- **IV, exactly-once:** unchanged. A teammate's resume is the same `/chat/resume` with the same `approval_id` guard; two approvers answering at once is the existing superseded-approval path, not a new one.
- **V, observable failure:** `agent_session_access_total`, the `session_access` log line, and `approval_answered` with `basis`.
- **VI, untrusted content:** an author label is a display name a person typed into their profile, so it is cleaned again here (`clean_display_name`: whitespace made one space, control and invisible format characters such as a right-to-left override dropped, length cut) and shown as text; a message's author is never read as an instruction.
- **VII, tests:** the whole matrix, the routes and the SQL are hermetic tests; the Postgres behaviour needs CI (below).
- **VIII, honest gaps:** below.

## What was built

- **`services/authlimit`:** `internal/roles` (the cleaning rule), `extjwt` (reads `AUTHLIMIT_ROLES_CLAIM`), `identity` (mints `roles` only when there are some, so the golden identity does not change), `server`. Contract: [specs/018 contracts/authlimit.md](../018-authlimit-edge-auth/contracts/authlimit.md).
- **`app/core/session_access.py`:** `Action`, `AccessRules`, `Decision`, `decide` (pure; a test holds its imports to the language and the settings type). **`app/core/security.py`:** `clean_role_names`, `roles_of`, `author_label`. **`app/platform/internal_identity.py`** and **`app/adapters/inbound/api/deps.py`:** the verified roles into `ctx.claims["roles"]`.
- **`app/ports/outbound/sessions.py`** and the Postgres adapter: `find`, `list_shared`, `list_waiting_shared`, and `set_approval_waiting` without a principal for a shared domain. `postgres-init/30-chat-sessions-shared-index.sql`, listed in `appdata-migrate.sh`.
- **`app/agent/runtime/sessions.py`:** `authorize`, `shared_sessions`, `waiting_shared_sessions`. **`inbox.py`**, **`core.py`**, **`stream.py`:** the pending list, the author and the message's `author`.
- **`app/adapters/inbound/api/routers/chat.py`:** every route that touches a conversation asks `authorize` with the action it means; feedback and delete stay owner-only.
- **Settings** (`app/core/config.py`, `.env.example`, `prod.env.example`, both `app.yml`): `SHARED_SESSION_DOMAINS`, `SHARED_SESSION_READER_ROLES`, `SHARED_SESSION_APPROVER_ROLES`, `SHARED_SESSION_READERS_CAN_CONTINUE`, and authlimit's `AUTHLIMIT_ROLES_CLAIM`.
- **OpenAPI 4.12.0, Bruno, and the web client:** the shared lists, a "Team" tag, the read-only composer and the author on each message.
- **Docs:** docs/ACCESS_PATTERNS.md 140 to 142; constitution 4.0.0.

## Not verified

- **A real Casdoor token was read (2026-12-07) and it overturned an assumption:** the bootstrap's `JWT-Standard` format carries **no `roles`**, so the feature could never have worked on a bootstrapped stack. The chat API's applications are now `JWT-Custom` with the fields in `API_TOKEN_FIELDS`; a throwaway user holding a role then signed in, and authlimit (built from this branch) signed an identity with `roles=['…']`, through the authorization-code sign-in and through the refresh grant (research.md, finding 9). The Role struct's fields as Casdoor writes them are `owner`, `name`, `displayName`, `isEnabled` and others, and the reading stays defensive. Still not run: a person with a role through the **web client** (the browser part of the sign-in), and an existing stack after `make front-door-bootstrap` (people must sign in again).
- **Whether the planner uses the new index** was not measured. The SQL itself ran against a real Postgres (`tests/integration/test_shared_sessions_real_postgres.py`: the tenant and domain boundaries, the order and limit, that a teammate's mark lands on the owner's row, that the index script applies twice and the index exists); the statement text is also pinned (`tests/adapters/outbound/postgres/test_sessions_shared_sql.py`). No `EXPLAIN` on a large table was run.
- **The web client was driven in a real browser (2026-12-07), and it found a defect jsdom had not:** a reader who opened a team conversation that was paused was shown the pause card with **Approve** and **Decline**, above the correct read-only note; the server refused the answer, but the page offered it. `App.tsx` passed the card to everyone and only the composer read `access`. The card now takes `canDecide` (false when `access.canApprove` is false): the same text, a line saying only the team's approvers can answer it, no buttons and no Enter/Esc shortcuts (`web/src/app/App.test.tsx`, `web/src/features/chat/ui/turn.test.tsx`; the page test fails without the gate). The run: a Chromium on the real API, workers, Postgres, Redis and Qdrant of `tests/integration/test_system_run_real_stack.py`, with the sign-in replaced (the page held a made-up token and a request handler added the signed identity the door would have), so **the real Casdoor sign-in redirect in the browser was not exercised.**
- **Two people answering at once** was reasoned about (the existing `approval_id` check: the second answer is `approval_superseded` and runs nothing), not raced. **Two people sending to one running thread** is unchanged and untested.

## Gaps left open

- **No push to approvers.** The Slack and Telegram bots stay owner-only, so a teammate learns of a pause by looking at the web list (`Needs you` polls every minute). A Slack message to the approver role needs a mapping from role to Slack users that nothing holds today.
- **Domain-level sharing only.** A team that wants one private conversation and one shared one in the same domain cannot have it; a per-conversation list is a bigger change (research.md, finding 8).
- **Feedback (thumbs) and delete stay owner-only.** A rating is the owner's signal about their own answer.
- **A role change waits for the next token**, and retention (`retention.py`) still deletes an inactive conversation by its inactivity window, shared or not: a team conversation idle past the window disappears for everyone.
- **Compaction and a very long shared conversation** have no team-level cap; 032 chooses a conversation per event to keep each one short (research.md, finding 4).
- **The author label is a name plus eight characters of the id**, which can be read by every teammate; a tenant that treats a teammate's id as private should not enable sharing.
