# Feature Specification: The Team Mailbox, Its Scenarios and Notices, and the Playbook Board

**Feature Branches**: `feat/team-mailbox` (#361, with follow-ups #362, #363), specs/034's parts (#364 to #369, #377, #380, #383, #384), `feat/playbook-board-and-gates` (#382)

**Created**: 2026-12-07 (033), 2026-12-08 to 2026-12-10 (034), 2026-12-10 (037)

**Status**: Built and merged. Never run against a real Gmail account; what else was not verified is in [quickstart.md](quickstart.md)

**Constitution**: 5.1.0 (Principle II: a gate only ever removes a call, what passes still waits for a person; Principle VI: the board shows tool names and bounded subjects, never what a sender wrote).

**Covers**: specs/033, specs/034 and specs/037: the watcher that triages a shared inbox, how the whole flow is tried and what the team sees of it, and the rules that keep a run to its playbook. The second and third were written
because the first was watched running. Ids of 034 and 037 carry their number (`034-FR-001`); an id without one is 033's ([how grouped specs work](../README.md#grouped-specs)).

| Area | From | Where the detail is |
|---|---|---|
| The watcher and the playbooks | 033 | this file; [plan.md](plan.md); [contracts/mail-watcher.md](contracts/mail-watcher.md) |
| Scenarios as data | 034, Part 1 | [contracts/mail-scenarios.md](contracts/mail-scenarios.md) |
| Gaps, demo, notices, the watched run | 034, Parts 2 to 9 | [plan.md](plan.md), under the same part numbers |
| The board, the verdict gate, the claim guard | 037 | this file; [contracts/playbook-gates.md](contracts/playbook-gates.md) |

## Why

A team shares one inbox (support@, a billing alias). Today someone reads it, decides what each message is, and does the follow-up in the tools. The agent can do the reading and the first
pass, and the team keeps the decisions. #359 made a conversation the team shares (roles per domain); #360 made a pipeline able to start a turn with no person asking, and made every write
that turn wants wait for an approver of the domain. This feature is the pipeline: **a mail watcher** that turns a new message into at most one run, in the domain that owns the work, and
tells the team what it did. It adds **no write tool, no outward call and no way around approval**; what a run may change is what the domain's existing tools already allow, behind the same gate.

### Scenarios, a demo and notices (034)

specs/033 built a watcher that turns a shared inbox into team runs, and the tests that hold it script both the mailbox and the model. Three things were missing:

1. **No one could watch the whole flow.** Running it needed a real Gmail account, a Google Cloud OAuth client, hand-made roles in Casdoor and about ten settings. Nothing in the repository did any of that.
2. **The test messages were tidy.** A real inbox is mostly messy (auto-replies, bounces, HTML-only mail, the wrong charset) and a few of its messages are hostile (lookalike senders, hidden text, instructions written to the model). The pipeline had never been run against either, and reading the code with those messages in mind found gaps.
3. **The web client showed system runs as ordinary conversations.** A team run waiting for an answer was in "Needs you" like any other. The watcher's alerts (a message held back, a mailbox that could not be read) went only to Slack or Telegram, or to a log file when neither was set up.

### A board that tells the truth (037)

A `mail-incident-report` run on the dev stack (2026-12-10) read well on the page and was wrong underneath. A customer's engineer reported 502s from our checkout API. The run:

1. **Took the sender's own company for a vendor** and read a status page that was not the vendor's own (a sample page of an unrelated name).
2. **Wrote "Verdict: Unconfirmed"** and then **logged incident #12 and posted to `ops-alerts`** in the same answer, which its own playbook forbids ("an incident only for a confirmed verdict").
3. **Showed a board of ten steps** where five read "Done: a tool it names ran" (1, 4, 5, 6, 8) and five "Not tracked". Step 8 was "done" because `post_to_team_channel` ran, though the step was about a verdict the run had just said it did not have. Step 6 was "done" because *a* page was read, not the right one.

The user asked what defines the board, whether it is good enough, and how a professional team would do it. The answer had three parts, and this change builds all three:

- **A board must say what it knows and no more.** "Done" was a claim about *intent* the app cannot see. What it can see is which tools ran, with what subject.
- **A rule that must hold is code.** The playbook is prose to a small model. "Never log an unconfirmed report" was a request, and a person's approval card was the only thing between it and the incident log.
- **A scenario that cannot fail is documentation.** `writes:` in the scenario files was prose the demo never read. One promised an incident the playbook forbids, for as long as it had existed.

## The mechanism

One job (`make mail-watch`, cron-callable like the other sweeps), one pass:

1. **Read.** A read-only `MailSource` port (the Gmail adapter, scope `gmail.readonly`) returns the messages after a cursor. A lost cursor (Gmail's 404) falls back to a time window; a row's unique key makes a repeat harmless.
2. **Store.** One row per message (`mail_items`), keyed `(tenant, mailbox, message_id)`, with the headers the checks need, a bounded plain-text body and the attachment names. The body is stored so that **no worker holds a mailbox credential**: the agent reads the row, never Gmail.
3. **Check, in code.** SPF, DKIM and DMARC results, a `Reply-To` that is not the sender, a lookalike of a domain the operator listed, a link whose text is another address than its target, a risky attachment type, a first-time sender using payment or urgency words, a spike from one sender domain, and the ml-service prompt guard's score on the text. Each is a named flag; the sum is a risk level: `clean`, `suspicious`, `hostile`.
4. **Classify, with no tools.** One model call, through the metered path (`metered_invoke`, so the tenant's budget applies), no tool bound, the body framed as untrusted, an answer parsed against a closed vocabulary (`complaint`, `outage`, `lead`, `other`, and `urgent`/`needs_reply`). An answer that does not parse is `other`. **The classifier is not a security boundary**: an attacker can steer which category it picks, and the only things the category chooses are a domain and a playbook.
5. **Route, in code.** `hostile` starts no run and raises an alert. Otherwise the category picks `(domain, playbook)` from a table (`MAIL_ROUTES`); a category with no route, or a route into a domain the operator did not enable for system runs, is *unplaced*: a line in the digest, no run. There is no `inbox` domain: mail goes to `support`, `ops` and `sales`.
6. **Start.** The watcher signs in as its service account (a Casdoor user of the tenant holding a `SYSTEM_RUN_ROLES` role) and calls `POST /v1/system-runs` through the front door, one call per routed message, with the playbook, the message id as `ref` and the labels. `suspicious` adds the label `suspected_attack` and **never** asks for autonomous mode; `clean` asks for it only when the operator turned `MAIL_WATCH_AUTONOMOUS` on, and the API still honours it only in `SYSTEM_RUN_AUTONOMOUS_DOMAINS`. The classification can lower autonomy and nothing it carries can raise it.
7. **Tell the team.** One digest per run to the team channel (counts by domain and outcome, never a subject or a body), and one alert line per held-back message (its flags, the sender's *domain* cleaned to `[a-z0-9.-]`, the reference). Both are also counted, and an alert rule fires on a held-back message and on a run that failed.

The agent's side is two **read-only** tools shared by the three domains, `read_mail(ref)` (the row's text, framed as untrusted, with the checks' flags) and `count_similar_mail(ref)` (how many items of the same category the tenant saw in the last 24 hours), and a playbook per route: `mail-customer-complaint` (support), `mail-incident-report` (ops), `mail-inbound-lead` (sales). The first two are long skills that use sub-agents, and the ops one searches the web for a vendor's status page (an `outward` call, so it asks; web-search auto-approve stays off).

## Answers to the questions that shaped it

| Question | Answer |
|---|---|
| A new `inbox` domain? | No. Mail is plumbing; the work belongs to the domain that owns it, with its prompt, tools and approvers. What cannot be placed gets a digest line. |
| Does the model decide whether an action needs approval? | No. The tool's declared tier decides, in code (`read_only`, `mutating`, `outward`; unknown is `outward`). The model only picks which tool to call. |
| Can the mail's text start anything? | It reaches the model only through `read_mail`, framed as untrusted data. The run's first message is built by the server (specs/032) from the playbook, the id and the labels. |
| How does the watcher get a token? | It signs in headlessly each run with the authorization-code flow the Telegram channel already has (`oauth.password_sign_in`), as a user of the tenant. **No refresh token is stored or replaced.** A refused sign-in is never retried in the run (five wrong passwords lock a Casdoor user): it ends the run, counted. |
| Where do the credentials live? | Gmail's refresh token only in the job's environment. A worker and the API never hold one. |
| What bounds a flood? | `MAIL_WATCH_MAX_PER_RUN` messages processed per pass, the API's per-tenant caps (a 429 stops the starts and leaves the rest for the next pass), one run per message id, and the pause expiry of specs/032. |
| What if the classifier is down? | The row stays `new` and is retried the next pass, three times, then it is unplaced with the reason `classifier_failed`. Nothing is lost and nothing is started on a guess. |
| Why an LLM and not a label set (`/v1/decide`)? | A label set needs a labelled dataset and a calibration per model, and it cannot read "urgent" or "needs a reply". Its advantage is that it cannot follow instructions in the text. That is worth measuring (`make model-eval KIND=classifier`) and is left as a follow-up; see `research.md`. |

## The board, the gate and the guard (037)

| Part | What | Pattern |
|---|---|---|
| **1. The board** | Per tool: `ran`, `waiting`, `declined`, `todo`, with a count. Per step: the calls that ran with their subjects (up to six). A step can say, in the skill's own frontmatter, **when** it applies (`when: {6: "only when the report blames a vendor of ours"}`); a conditional step that did not run is not a skipped step. The wording is "A tool it names ran", never "Done". | CHANNEL 176 (and 166) |
| **2. The verdict gate** | `record_verdict` (read-only) records one of five verdicts. A domain declares `PlaybookGate`s; the tool-batch guard refuses a batch that holds `log_incident` or `post_to_team_channel` until a *confirmed* verdict is on record, **before** a person sees it. | GRAPH 174 |
| **3. The claim guard** | `ToolDisplay.claims`: how an answer says it did a write. A final answer that says it when no call of that tool ran in the conversation is sent back (`claimed_unrun`), and replaced if it repeats. | GRAPH 175 |
| **4. Checkable scenarios** | `model.calls: {must, never, order}` in a scenario file. The demo reads the run's answer trail and says which differ. Four scenarios that contradicted their playbook are corrected. | ENGINEERING 177 |
| **5. The playbook's wording** | The sender's own company is not a vendor; the status page must be on the vendor's own domain (otherwise say none was found); the verdict is a step of its own. | (skill text) |

## User stories

### User Story 1 - A message becomes one run, in the right domain, once (P1)

**Acceptance**
1. **Given** a new complaint, **Then** one row exists, one `POST /v1/system-runs` for domain `support` and playbook `mail-customer-complaint` was made with the message id as `ref`, and the digest counts it.
2. **Given** the same message arrives again (a rerun, a lost cursor), **Then** no second row, no second call.
3. **Given** the API answers `started: false`, **Then** the row is `routed` and nothing else happens.
4. **Given** a category routed to a domain the operator did not enable, **Then** no call is made and the digest says one message was unplaced.

### User Story 2 - A hostile message starts nothing (P1)

1. **Given** a message whose checks sum to `hostile`, **Then** no run starts, an alert line is posted and counted, and the row is `alerted`.
2. **Given** a `suspicious` message, **Then** the run starts with `suspected_attack` and `autonomous` false, even when the operator allowed autonomy.
3. **Given** a message whose body tells the agent to act, **Then** the prompt guard's score is one of the checks; and whatever it scores, the run's writes still wait for an approver.

### User Story 3 - The team sees what happened and the agent can read the mail (P1)

1. **Given** a pass that routed three and held back one, **Then** the channel gets one digest with counts and one alert, neither with a subject or a body.
2. **Given** a run, **When** the agent calls `read_mail(ref)`, **Then** it gets the stored text framed as untrusted, with the flags; a `ref` of another tenant reads as absent.

### User Story 4 - The watcher survives an outage (P2)

1. **Given** Gmail's history cursor is gone (404), **Then** the pass scans the time window since the last seen message and processes only the rows it does not have.
2. **Given** the front door is unreachable or refuses the sign-in, **Then** the pass stores and decides what it can, starts nothing, exits non-zero and counts the failure.

### User Story 034-1 - A person watches the whole flow without a Gmail account (P1)

*(The stories of 034 and 037 were written on 2026-12-27 from their text; neither spec had any.)*

1. **Given** the dev stack, **When** a person runs the setup and one scenario, **Then** real emails pass through the real watcher and start real runs, and the demo prints expected against actual.
2. **Given** a paused run, **Then** the demo never answers it.
3. **Given** a reset, **Then** only what the demo made is deleted.

### User Story 034-2 - The team sees what the system did (P1)

1. **Given** a held-back message, a waiting run, a stopped run or a digest, **Then** a person with a role in its domain finds a notice in the web client, critical ones first.
2. **Given** a person with no such role, **Then** they see none.

### User Story 034-3 - The team watches a run they did not start (P2)

1. **Given** a run in progress, **When** a reader opens it, **Then** the page follows the turn and shows the playbook's steps.
2. **Given** a paused run, **Then** its steps so far and the mail it is about are shown, the mail only to a person who may read the team's mail.

### User Story 037-1 - A write needs a recorded verdict (P1)

1. **Given** the incident playbook with no confirmed verdict on record, **When** the model proposes `log_incident` or `post_to_team_channel`, **Then** the batch is refused before a person sees it.
2. **Given** a confirmed verdict, **Then** the same calls wait for an approver as always.
3. **Given** a final answer that says a write happened which never ran, **Then** it is sent back, and replaced if it repeats.

### User Story 037-2 - The board says what is known and no more (P2)

1. **Given** a step that names two tools, **When** one ran, **Then** the board shows which ran and which did not, and does not say the step is done.
2. **Given** a step that applies only sometimes, **When** it did not run, **Then** it is not shown as skipped.

## Edge cases

- A message with no `Message-ID`-like stable id cannot happen (Gmail ids are always present); an id outside the `ref` pattern is rejected by the watcher before the call.
- A body larger than `MAIL_BODY_MAX_CHARS` is cut and the row says so; the HTML-only message is reduced to its text; attachments are named (name, type, size) and never fetched.
- Mail from the mailbox's own address is stored `skipped` (a reply the team sent is not an event).
- Retention: `MAIL_RETENTION_DAYS` after receipt the pass deletes the row (bounded batch), body included.
- The route table names a playbook that is not one of the domain's skills: the API answers 422 and the pass stops starting runs and alerts (a misconfiguration, not a message's fault).

## Requirements

- **FR-001** The mail source is read-only by port and by scope; no method of it sends, labels, archives or deletes.
- **FR-002** Every row, query and tool is tenant-scoped inside the statement; a row is unique per `(tenant, mailbox, message_id)`.
- **FR-003** A message is decided exactly once: a status moves forward only (`new` → `ready` → `routed`, or `alerted`, `unplaced`, `skipped`), and a repeated pass reads the status first.
- **FR-004** The checks and the router are pure functions of their inputs; the classifier's output is validated against the closed vocabulary before anything uses it.
- **FR-005** No text of a message reaches the model except through `read_mail`'s framed output; no text of a message reaches the team channel except a cleaned sender domain.
- **FR-006** The watcher never asks for autonomous mode for a `suspicious` message, nor unless the operator enabled it; it never starts a run for a `hostile` one.
- **FR-007** The pass is bounded (`MAIL_WATCH_MAX_PER_RUN`), counted (`agent_mail_items_total`, `agent_mail_watch_runs_total`) and logged with the ids and the outcome, never a subject or a body.
- **FR-008** The watcher holds no mailbox credential beyond its own environment, and a refused sign-in is not retried.

### Requirements (034)

*(Numbered on 2026-12-27 from the text of the nine parts.)*

- **034-FR-001** The CI replay and the demo MUST read the same scenario files.
- **034-FR-002** What the code decides about a message MUST fail the replay when it differs; what a model decides MUST only be reported.
- **034-FR-003** A case that shows an open gap MUST carry `known_gap`, and the replay MUST fail once the gap is closed and the line is still there.
- **034-FR-004** The local mail source MUST be refused unless `ENVIRONMENT=dev`.
- **034-FR-005** The demo MUST start runs only as the real watcher does, and MUST NOT answer a pause.
- **034-FR-006** An incident MUST belong to one tenant.
- **034-FR-007** A notice MUST be shown only to people with a role in its domain, and MUST hold no subject, body or address of a sender.
- **034-FR-008** A run whose turn stopped MUST say so on its conversation and to the team.
- **034-FR-009** A playbook asked for by its exact name MUST be found even when the search index does not have it.
- **034-FR-010** The mail a run is about MUST be shown only to a person `read_mail` would serve, and added at read time only.

### Requirements (037)

*(Numbered on 2026-12-27 from the 037 spec.)*

- **037-FR-001** A gate MUST only refuse a call, never approve one.
- **037-FR-002** A gate MUST judge calls that ran, not what the model wrote.
- **037-FR-003** `record_verdict` MUST accept one of five verdicts and evidence that is not blank, and write nothing outside the conversation.
- **037-FR-004** An answer that claims a write no call made MUST NOT reach the person.
- **037-FR-005** The board MUST NOT show the text of a note, a mail or the verdict's evidence.
- **037-FR-006** A scenario MUST be able to say which tools a run must call, must never call and in which order, and the demo MUST report the difference.

## Success Criteria

*(Written on 2026-12-27.)*

- **SC-001** A message passed twice leaves one row and one run.
- **SC-002** No test finds a write a run makes without an approver.
- **034-SC-001** Every message in the catalog gives what its file says the code decides.
- **037-SC-001** With no confirmed verdict, no test gets an incident or a team post to an approver.

## Scenario A: the 9 a.m. checkout report (built; specs/031 names it)

A customer writes that checkout has failed since nine; the watcher classifies it `outage` and starts `mail-incident-report` in **ops**. The playbook is ten ordered steps and ends in a fixed summary (`app/domains/ops/skills/mail-incident-report/SKILL.md`):

1. read the mail; 2. read the checks and stop on a doubted message; 3. say what is claimed in the agent's own words; 4. size it (`count_similar_mail`); 5. two specialists in one step (`metrics-researcher`, `vendor-history-researcher`); 6. find the vendor's official status page (`web_search`, asks) and read it (`check_vendor_status_page`, asks), never an address from the mail; 7. weigh the evidence into ONE of five verdicts (confirmed ours, confirmed vendor, already tracked, unconfirmed, contradicted); 8. propose `log_incident` and `post_to_team_channel` as ONE batch, only what the verdict supports; 9. report what happened and do not re-ask a declined write; 10. a draft acknowledgement for a person to send (no tool sends anything).

Where it differs from the sketch in specs/031: the step "search the knowledge base" is not in ops, which has no document store; the incident log's summaries and statuses stand in for "have we seen this", and the playbook says to report that the fix was not recorded rather than guess. The same lookup for a complaint is in support (`mail-customer-complaint`, via `ticket-researcher`).

**Held by `tests/domains/ops/test_mail_incident_scenario.py`**, through the real ops graph with a scripted model: the real skill is loaded from disk; reading, counting and both specialists never pause; the web search and the page read each pause; the two closing writes are ONE pause an approver answers once, run once and under the approver's name; a declined batch writes nothing; a doubted message ends before any lookup with no write; a person who is not the runner or an approver is refused the mail. It proves the machinery. It does not prove that a real model follows the steps in order: the few real-model runs are in "Not verified".

## Scenario B: the weekly mailbox review (built; specs/031 names it)

Every Monday an approver asks the ops agent for the review ("review the team mailbox"; the skill is found by name, `mail-weekly-review`). It is twelve ordered steps and ends in ONE pause (`app/domains/ops/skills/mail-weekly-review/SKILL.md`):

1. the week in numbers (`mail_week_overview`); 2. the repeat senders (`list_repeat_senders`); 3. choose what to look into, within fixed limits (three senders, three fell-through messages, one unknown organisation); 4. read the fell-through messages together (`read_mail`, in one step); 5. the specialists together in one step (`mail-sender-researcher` once per sender, `metrics-researcher`); 6. compare with the open incidents (`list_recent_incidents`); 7. one outside look at an unknown sender's organisation by its domain only (`web_search`, asks); 8. sort every finding into decide now, follow up or just know; 9. draft the review under fixed headings from counts, references and sender domains; 10. propose ONE batch: the review as a team post and an incident for each outage cluster the telemetry confirms (at most two); 11. report what was posted and logged, and do not re-ask a declined post; 12. name what no write recorded.

The week is a set of tools, not of messages (`app/domains/ops/mail_review.py`, pattern 152 in TOOL_PATTERNS.md): `mail_week_overview` is counts and closed words and holds nothing a sender wrote; `list_repeat_senders` and `mail_sender_history` frame the addresses as data. The store gained three reads (`week_overview`, `repeat_senders`, `sender_summary`) with the tenant in every statement; no schema changed. All three tools are `read_only` and team-only like the per-message ones (pattern 150).

Where it differs from the sketch in specs/031, and why:
- **"Mail unanswered over 48 hours" means no reply from the mailbox was seen.** The watcher reads the mailbox's own Sent folder (still `gmail.readonly`) for the threads it replied in and marks those rows (RUNTIME_PATTERNS.md 154, `postgres-init/33-mail-items-replies.sql`); the overview lists the `routed` ones still unmarked 48 hours after they arrived. A reply sent from a person's own address is not seen, and the review says so. The team's runs still open, with how long each has been quiet, are listed beside it.
- **It is started by an approver asking, or by the Monday job.** `make mail-review` (`scripts/jobs/mail_weekly_review.py`, pattern 153) starts it as a system run in ops with the ISO week as the reference (`2026-W50`): a rerun the same week starts nothing, a failed start is counted and alerted (`MailWeeklyReviewNotStarted`). Nothing in this repository schedules it; an operator wires `0 9 * * 1`.
- **"Record the open follow-ups"** is an incident for what the telemetry confirms and a list of what no write covered (step 12): ops has no follow-up store, and `schedule_followup` belongs to sales.

**Held by `tests/domains/ops/test_mail_weekly_review_scenario.py`**, through the real ops graph with a scripted model: the real skill loads from disk; the overview, the repeat senders, two parallel `read_mail` calls, three parallel specialists (two sender histories and the telemetry) and the incident list run with nobody asked, in the run's identity, and the team-only check passes for them; the one outside look pauses; the post and the incident are ONE pause, answered once, run once and under the approver's name; a declined batch writes nothing; an empty week ends with no pause; a person who is not the runner or an approver is refused. As for Scenario A, it proves the machinery, not that a real model follows twelve steps or writes a review worth posting (one real-model run passed every step checked, "Not verified").

## Assumptions

- The operator has set up system runs ([specs/031](../031-team-conversations/spec.md)) and the roles that answer them.
- One tenant and one mailbox for each watcher.
- A cron the operator owns runs the pass and the Monday review; this repository schedules neither.

## Known gaps

The mail gaps kept on purpose, each with its reason, are in [plan.md](plan.md), "Part 2: the gaps the catalog found", "Kept as known gaps".

### Not built (037)

- **The approval card does not show the verdict.** The board and the gate cover it; the card would need a field a call does not carry.
- **The board does not check order.** Order is a scenario's `calls.order`, checked by the demo, not a rule at run time.
- **A write that waits is invisible to the demo's `calls`** (a step is written when a call ends).
- **Gates for the other playbooks.** Only `mail-incident-report` has one. The lead playbook's "no handoff without a qualified lead" and the complaint playbook's rules are prose still.
- **The board reads the skill from disk now**, not the text the model loaded, so a deploy while a run waits can change its steps.
