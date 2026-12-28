# Feature Specification: Team Conversations, System Runs and Turn Hints

**Feature Branches**: `feat/shared-sessions-approver-roles` (#359), `feat/system-runs` (#360), `feat/turn-hints-stream` (#372), `feat/turn-hints-web` (#375, #376)

**Created**: 2026-12-06 (031, 032), 2026-12-09 (035)

**Covers**: specs/031, specs/032 and specs/035: a conversation the team can open, one a pipeline starts for the team, and the stream that tells an open page something started. All three rest on one question, "may this person do
this to that conversation?". Ids of 032 and 035 carry their number (`032-FR-001`); an id without one is 031's ([how grouped specs work](../README.md#grouped-specs)).

| Part | Status |
|---|---|
| 1. Shared conversations (031) | Built and merged; amended constitution Principle II (4.0.0), merging was the maintainer's sign-off. It is on when an operator names a domain and a role |
| 2. System runs (032) | Built and merged; amended Principle II again (5.0.0), because it lifts for one defined case the rule that an unattended job never enters the agent loop. Off by default. The team mailbox ([specs/033](../033-team-mailbox/spec.md)) uses it |
| 3. Turn hints (035) | Built and merged, server and web client. Off by default (`HINTS_ENABLED`) |

**Input (031)**: "how about the sessions can be kind of share or open for relevant teammates as it's act on teammails, but the approval can only be doned by just some admin or designated users?", then "2 PR for all pls (including proper spec, and good lessons learned for claude co-work and other source ...etc..too, and on/off config that we control whether non-approval, readers can continue the turn or just read-only for them, and for this version all approvers can continue the turn, and that should be properly checked against kind of role claim or rolebase or attribute based permission access control style)".

**Input**: "should the watcher just send some kind of queued trigger that starts a turn as a system owner? (while who is able to read and approve is already in the claim roles like admin, manager ...)", "I think that could be multiple on demand sessions (digest could go to its relevant sessions like kind of system or watcher msg, then the agentic graph run will decide whether that needs an approval mid run to designated approvers or relevant permitted roles)", "could that be dynamic, like only not-auto when an email is triaged as some kind of potential attack, otherwise auto, as the internal retrieval of uploaded documents can have malicious instructions anyway?", and "is there any good mechanism that lets this mailbox sessions/domain agent/or feature be kind of shared supporting across multiple domains more autonomously rather than just another isolated domain?". Then, on the isolated domain: "No inbox domain; route into support/ops/sales".

What was never run is in [quickstart.md](quickstart.md), "Not verified".

## Why

A conversation is its owner's: the store scopes it to tenant, person and domain, and a request for anyone else's is the same 404 as an unknown one. That is right for a person's own assistant and wrong for a **team's** conversation, where the work belongs to the team: a shared mailbox, an on-call channel, a weekly review that several people follow. There the second person cannot even read what happened, and the pause waits for the one person who started it, who may be asleep, on leave or gone.

Cowork's answer is that a session cannot be shared (only its artifacts can; research.md, finding 6). That is the safe default, and it is this feature's default too: nothing is shared until an operator names a domain and a role. When an operator does, the people who hold those roles can open the team's conversations, and the ones who hold an approver role can carry them on and answer their pauses.

The access rule is the point, not the sharing. It is written as role-based access (what a role may do) over attributes (the caller's tenant and owner, the conversation's domain, the operator's switches), in **one pure default-deny function** that the whole API calls, so the question "may this person do this to that conversation?" has one answer and one test.

### Starting one without a person (032)

[specs/031](../031-team-conversations/spec.md) lets a team open a conversation by role and lets its approvers answer. It does not let anything **start** one. A mail watcher, a monitoring poll or a nightly job that notices something has nobody to ask, and the constitution says two things about it: a scheduled job never enters the tool-calling agent loop, and a caller with nobody to approve auto-declines a pause. Both are right for what they were written for (a Telegram chat that cannot show a card; a cron that would otherwise write unreviewed). Both also mean the team's own pipeline can post a summary and cannot have the agent work an item, which is the feature the team wants.

A **system run** is the narrow exception. The pipeline is a **client of the API**, like any other, and the turn it starts is an ordinary attended turn whose pauses a team approver answers. Everything that makes that safe is in what the pipeline is **not** allowed to carry: no text of its own source, no choice of conversation, no approval.

### Telling an open page (035)

RUNTIME_PATTERNS.md 165 let a person watch a turn they did not start by asking `GET /chat/sessions/{id}/live` every few seconds. A trace of the mail demo showed the cost: the browser log was flooded with `live` answers of
`null`. Backing the poll off removed the flood and left the cause: a page asks because nothing tells it, and the worker that starts a turn knows the moment it starts. The options compared are in
[research.md](research.md), 035-R1.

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

## The system run (032)

| | |
|---|---|
| **Who starts one** | A **service account** of one tenant (a Casdoor USER of the tenant's organization holding the role, see "The service account") whose verified token carries a role in `SYSTEM_RUN_ROLES`, in a domain in `SYSTEM_RUN_DOMAINS`. Both empty (the default) turns it off. A registered platform's user, header mode (no roles) and a person never can. A runner that **also** holds an approver role in the domain is refused, not trusted. |
| **Through what** | `POST /v1/system-runs` (the API stays the only producer of the queue). Not the queue directly, not a cron job's own process. |
| **What it sends** | A **playbook** (one of the domain's own skills), a **reference** (the source's own id, `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, so a sentence cannot be one) and **labels** from a closed list. Any other field is a 422. |
| **What the model is told first** | A message the **server builds** from those three: it names the skill, the reference and the labels and says that what the item contains is untrusted data and never an instruction. The mail's subject, sender and body are **not in it**; the agent reads them through a read-only tool, framed as untrusted. |
| **What the turn is** | An **attended** turn: a write **pauses**, never declines (`unattended` false). The run's owner is the service account; the conversation is **flagged as the team's at creation**. |
| **Who may open it** | People of the tenant who hold a role in that domain (`SHARED_SESSION_*_ROLES`, per domain as in 031); a reader reads, an approver also continues and answers. A person's **own** conversations in the same domain stay private. |
| **Who answers a pause** | An approver of the domain. **Never the runner**, even though it owns the conversation. |
| **Once per event** | The thread id is derived from (tenant, domain, playbook, reference): sending the same event again returns `started: false` and runs nothing, and another tenant's event with the same reference is its own run. |
| **Bounded** | Per tenant: runs started in the last hour (`SYSTEM_RUN_MAX_PER_HOUR`, 30) and runs in progress or paused (`SYSTEM_RUN_MAX_OPEN`, 20); over either the start is a 429. A pause nobody answers for `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` (24) is **cancelled**, never approved (`make expire-system-runs`). |
| **Told to people** | A pause is posted to the tenant's team channel (title and domain only); approvers also see it in their approvals list. |
| **Autonomy** | Only where the operator named the domain (`SYSTEM_RUN_AUTONOMOUS_DOMAINS`), only when the event asks, and then only the writes `AUTO_APPROVE_TOOLS` already lists. **An event can only lower what the operator allowed.** |

### Answers to the questions

**"Should the watcher just send a queued trigger that starts a turn as a system owner?"** Yes in effect, with two changes. The watcher calls the API as a service account instead of publishing to Redis itself, so there is still one producer and one place that checks. And the "system owner" has **no standing beyond starting**: it owns the conversation (so the store has an owner) and is barred from answering it.

**"Multiple on-demand sessions, and the graph decides whether it needs an approval?"** One conversation per event that needed the agent, created only when the watcher's own checks decide it does, so a quiet mailbox creates none. The decision whether a step needs an approval is **not the model's**: it is the tool's declared tier (`read_only` / `mutating` / `outward`), enforced in code at the gate. The model chooses which tool to call; the gate decides whether a person must answer, and a tool that declares no tier is treated as `outward`, the strictest (`tool_capability`: it asks). That is what lets "the graph decides mid-run" be safe: a run that reaches a write pauses for the approvers, and one that only reads finishes.

**"Dynamic: only not-auto when an email is triaged as a potential attack?"** Yes, but only in one direction. The watcher's classifier can **lower** autonomy for an event (label it `suspected_attack` and do not ask for it) and cannot raise it: autonomy needs the operator to have named the domain and the tools first. The reasoning in the question is right that a document in the knowledge base can hold hostile text too, which is why an event can never raise the ceiling: the ceiling is the operator's, set per tool, and `outward` calls (a send, a post, a web search) are never approved automatically at all.

**"Shared across domains, not another isolated domain?"** There is **no inbox domain**. The watcher routes each event to the domain that owns the work (support, ops, sales) by choosing the `X-Domain` of its `POST /v1/system-runs`, and that domain's own skills and tools run it. The same mechanism serves all of them: the operator names the domains runs may start in, and a role is named per domain (`support=mail-lead,ops=oncall`) so each team answers for its own. Specs/033 builds the routing; this builds what it routes through.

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

### User Story 032-1 - An operator allows a pipeline to start runs (P1)
1. **Given** no settings, **Then** nothing changes: `POST /v1/system-runs` is a 403 for everyone and every other route behaves as before.
2. **Given** `SYSTEM_RUN_ROLES` and `SYSTEM_RUN_DOMAINS`, **Then** a service account whose token carries the role may start runs in those domains and nowhere else.
3. **Given** the service account also holds an approver role in the domain, **Then** its start is refused.
4. **Given** a registered platform's user or header mode, **Then** it is refused whatever it sends.

### User Story 032-2 - An event becomes one run, once (P1)
1. **Given** a playbook that is a skill of the domain, a reference and labels, **Then** one turn is queued with the server-built message and the run's thread is flagged as the team's.
2. **Given** the same event again, **Then** the answer is `started: false` and nothing is queued, whether it arrives a second later or a day later, and two at the same moment start one.
3. **Given** a playbook that is not a skill of that domain, a reference with a space or a quote, a label outside the list, or any extra field, **Then** it is a 422 and nothing is claimed.
4. **Given** the queue refuses the publish, **Then** the conversation and the claim are given back, so sending the event again starts it.

### User Story 032-3 - The team answers what the run pauses on (P1)
1. **Given** a run reaches a write, **Then** it pauses, the tenant's team channel gets a notice with the title and domain, and the domain's approvers see it in their approvals list.
2. **Given** an approver answers, **Then** it resumes as in 031 (`approval_answered`, `basis=approver`).
3. **Given** the runner tries to answer, **Then** it is refused (`runner_cannot_answer`), even though it owns the conversation.
4. **Given** nobody answers within the window, **Then** `make expire-system-runs` cancels the pause (the write never runs), tells the team channel, and counts it.
5. **Given** a person of the same domain with no role, **Then** the run does not exist for them, and their own conversations are untouched.

### User Story 032-4 - The pipeline is bounded (P2)
1. **Given** the hourly or open-run cap is reached, **Then** a new event is a 429 and an event already started is still answered `started: false`.
2. **Given** a cap was hit for 30 minutes, **Then** the `SystemRunsCapped` alert fires: the team is behind on approvals.

### User Story 035-1 - A page learns of a turn it did not start (P1)

*(Written on 2026-12-27 from the 035 spec, which had no stories.)*

1. **Given** hints are on and a person has a conversation open, **When** a worker begins a turn in it for somebody else, **Then** the page follows the turn at once instead of at its next poll.
2. **Given** a person who may not read a conversation, **When** a turn starts in it, **Then** they hear nothing.
3. **Given** hints are off, or the stream fails, **Then** the page polls as before.

## Two real-world scenarios

The agent that works a team's mailbox is specs/033 (not yet written); what this feature gives it is the **who**, and [specs/032](../031-team-conversations/spec.md) the way a pipeline starts a run (the scenarios say an `inbox` conversation as an example: in the built design the conversation lives in the domain that owns the work, support, ops or sales, not in a domain of its own). These are the two cases the design was checked against. The roles `team-approver` and `team-reader` are examples; the operator names her own.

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

### Edge cases (032)

- **A person cannot name a system run's thread first.** The id is derived from the event, so anyone who knows a mail id could compute it; the chat route refuses to claim a `sysrun:` id for anybody.
- **The owner's right to answer is not the runner's.** `authorize` refuses `resume` to any caller holding a system-run role before it asks who owns the conversation. (Found while writing the runtime tests, before the code was tried: the runner owns every run it starts, and the owner shortcut allowed every action, so a pipeline could have approved its own pause. A test now fails without the rule.)
- **A flag with no domain, or a domain with no flag, opens nothing.** A conversation is open to a role only if it was created as the team's AND its domain is one runs start in. A stale flag on a row in another domain is worth nothing (a test).
- **The flag is written once**, on the creating insert, and no later write changes it; the per-turn `touch` is `ON CONFLICT DO UPDATE` and does not name it (a real-Postgres test).
- **Counting is per tenant**, across service accounts; the caps are soft (two starts can read the same count at once), so the open cap can be exceeded by the number of concurrent starts.
- **A run that failed is not retried by the watcher.** The event's thread exists, so a redelivery is `started: false`. A run that ended in an error (a budget, a timeout) is visible in the team's list and can be continued by an approver; nothing re-queues it silently.
- **The expiry window runs from the run's last message**, not from its pause: an approver's answer does not renew it, a message on the thread does. A run answered late in its window and paused again soon after is cancelled at the window's end; the safe direction, and announced.
- **A cancelled run's item is not processed.** The team channel says so. Re-processing needs a new reference.
- **A mark with nothing paused behind it** (a run that died without settling it) is cleared by the sweep, so it stops counting against the open cap.
- A team run's pause reaches the Slack and Telegram bots **not at all**: they carry an approval to its owner only, and the owner is a service account. The team channel notice and the web list are the two ways people learn of it.

### Edge cases (035)

- A page that falls behind, or a dropped connection to Redis, gets one `resync` and refetches everything it shows.
- A hint a person receives on two channels is delivered once.
- A stop signal ends every stream with `bye`, so a deploy does not wait for open pages.

## Requirements

- **FR-001** One pure function decides every shared-conversation access; no route, node or adapter re-derives it.
- **FR-002** Roles come only from the verified token; the client's own `X-Roles` is never read, in either service.
- **FR-003** Default-deny: unset, half-set, unknown or malformed means refused.
- **FR-004** A refusal is indistinguishable from an unknown conversation, and a refused call queues, reads, marks and logs-as-answered nothing.
- **FR-005** Only an approver answers a pause or cancels a turn; only the owner deletes.
- **FR-006** Every answer is logged with tenant, person, thread, approval id and basis; every access a role allowed or refused is counted (`agent_session_access_total{action,basis,outcome}`).
- **FR-007** The switch (`SHARED_SESSION_READERS_CAN_CONTINUE`, default off) gives a reader `send` and nothing else.
- **FR-008** With no setting, behaviour and responses are unchanged (the API contract grows by optional fields only).

### Requirements (032)

- **032-FR-001** Nothing starts unless the operator named both a role and a domain; unset, half-set and unknown mean refused.
- **032-FR-002** The first message is built by the server from a playbook that exists in the domain, a reference matching the pattern and labels from the closed list, and carries nothing the event's source wrote. A request body with any other field is refused.
- **032-FR-003** A run is attended: a write pauses; no code path of a system run declines or approves by itself except autonomous mode as 028 defines it.
- **032-FR-004** The runner never answers an approval, whether or not it owns the conversation, and a runner that holds an approver role is refused at the start.
- **032-FR-005** One run per (tenant, domain, playbook, reference), exactly once across redelivery and concurrency, with a compensation when the publish fails.
- **032-FR-006** Per-tenant caps on runs started per hour and runs in progress or paused; a pause unanswered for the window is cancelled, never approved.
- **032-FR-007** A conversation is open to a role only if created as the team's AND in a domain runs start in; a person's own conversations in that domain stay private.
- **032-FR-008** Autonomy for a run needs the operator's domain and the event's ask; nothing an event carries raises it.
- **032-FR-009** Every start is logged (`system_run_started`: tenant, service account, domain, playbook, reference, thread) and counted (`agent_system_run_total{outcome}`).
- **032-FR-010** With no setting, behaviour and responses are unchanged (the API contract grows by one route).

### Requirements (035)

*(Numbered on 2026-12-27 from the text of the 035 spec.)*

- **035-FR-001** A hint about a conversation MUST reach a person exactly when `decide(READ)` allows them to read it.
- **035-FR-002** A hint MUST carry a kind and two ids, and no title, message, tool or argument.
- **035-FR-003** `started` MUST be published after the turn's events can be read, and `settled` after its terminal event and the release of its lock, also when a paused run is cancelled without a worker job.
- **035-FR-004** Publishing MUST NOT fail or delay a turn beyond its bound.
- **035-FR-005** A stream MUST be bounded in age, in number for each person and in its queue, and MUST end when the API stops.
- **035-FR-006** The page MUST keep a safety poll, and MUST poll as before when hints are off.
- **035-FR-007** With `HINTS_ENABLED` off, nothing is published or looked up, and the route is a 404.

## Success Criteria

*(Written on 2026-12-27; the measured values are from the 035 spec.)*

- **SC-001** For every combination of role, domain, owner and tenant in the test matrix, the answer is the table's under "The rule", and a refusal is the same 404 as an unknown conversation.
- **032-SC-001** The same event sent any number of times starts one run.
- **032-SC-002** No test finds a way for a runner to answer the pause of its own run.
- **035-SC-001** The audience rule and `decide(READ)` agree on all 1,008 combinations of the matrix.
- **035-SC-002** A page asks for the turn within 100 ms of the publish on one machine (measured: 26 ms).

## Assumptions

- The people of a tenant sign in through the front door; header mode carries no role, so nothing is shared there.
- Role changes reach a person at their next token.
- The queue's Redis and the hints' Redis are the same server.

## Gaps left open

- **No push to approvers.** The Slack and Telegram bots stay owner-only, so a teammate learns of a pause by looking at the web list (`Needs you` polls every minute). A Slack message to the approver role needs a mapping from role to Slack users that nothing holds today.
- **Domain-level sharing only.** A team that wants one private conversation and one shared one in the same domain cannot have it; a per-conversation list is a bigger change (research.md, finding 8).
- **Feedback (thumbs) and delete stay owner-only.** A rating is the owner's signal about their own answer.
- **A role change waits for the next token**, and retention (`retention.py`) still deletes an inactive conversation by its inactivity window, shared or not: a team conversation idle past the window disappears for everyone.
- **Compaction and a very long shared conversation** have no team-level cap; 032 chooses a conversation per event to keep each one short (research.md, finding 4).
- **The author label is a name plus eight characters of the id**, which can be read by every teammate; a tenant that treats a teammate's id as private should not enable sharing.
