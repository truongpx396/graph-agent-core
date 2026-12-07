# Feature Specification: the team mailbox, a watcher that triages a shared inbox and starts a run for what the team must decide

**Branch**: `feat/team-mailbox` (stacked on `feat/system-runs`, #360, which is stacked on `feat/shared-sessions-approver-roles`, #359) | **Date**: 2026-12-07 | **Status**: built, see "What was built" and "Not verified"

## Why

A team shares one inbox (support@, a billing alias). Today someone reads it, decides what each message is, and does the follow-up in the tools. The agent can do the reading and the first
pass, and the team keeps the decisions. #359 made a conversation the team shares (roles per domain); #360 made a pipeline able to start a turn with no person asking, and made every write
that turn wants wait for an approver of the domain. This feature is the pipeline: **a mail watcher** that turns a new message into at most one run, in the domain that owns the work, and
tells the team what it did. It adds **no write tool, no outward call and no way around approval**; what a run may change is what the domain's existing tools already allow, behind the same gate.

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

## Constitution check

- **II, approval (non-negotiable):** unchanged and exercised. No write or outward tool is added. Both new tools are `read_only`; a run's writes wait for an approver; the watcher never asks for autonomy for a message the checks doubt. The classification can only lower autonomy (FR-006).
- **I, tenant isolation (non-negotiable):** FR-002. The watcher serves the one tenant the operator names (`MAIL_WATCH_TENANT`).
- **III, typed tools:** two fixed, typed, read-only tools; the playbooks are skills.
- **IV, exactly-once (non-negotiable):** FR-003 and the unique key; the start is idempotent by the reference (specs/032).
- **V, bounded, observable failure:** FR-007, a timeout on every call, an alert on a held-back message and on a failed run.
- **VI, untrusted content:** FR-005; the whole mail is untrusted data and the design never trusts the classifier.
- **VII, tests:** the checks, the router, the pipeline, the adapter (against recorded responses) and the tools are hermetic; the SQL runs against a real Postgres.
- **VIII, honest gaps:** "Not verified" below.

## What was built

One pull request (past the repository's usual ceiling: the ports, the Gmail adapter, the store, the checks, the classifier, the pipeline, the job, two tools, three playbooks and their tests belong together, and a split would leave a half that cannot be run).

- **Ports and storage:** `app/ports/outbound/mail.py` (`MailSource`, read-only; `MailStore`), `postgres-init/32-mail-items.sql` (`mail_items`, `mail_cursors`; on the `appdata-migrate` list), `app/adapters/outbound/postgres/mailbox.py` (compare-and-set statuses, tenant in every statement, ids and cursor in one transaction).
- **Gmail adapter:** `app/adapters/outbound/gmail/` (`source.py`: refresh grant, `history.list`, the 404 fallback to a time window, `messages.get`; `mime.py`: headers, nested parts, HTML reduced to text, links, attachment names). Scope `gmail.readonly`.
- **The pipeline (`app/mailbox/`):** `checks.py` (eight named flags, weights held by tests, `clean`/`suspicious`/`hostile`), `classify.py` (one metered call, no tool, a closed answer), `routing.py` (pure: hostile first, then the route table, then labels computed in code), `watch.py` (list, store, fetch, check, classify, route, start, tell, forget).
- **The job:** `scripts/jobs/mail_watch.py` and `make mail-watch`: signs in once per run as the service account with the headless authorization-code flow (nothing stored), calls `POST /v1/system-runs` through the front door, never retries a refused sign-in, exits 0, 1 or 2.
- **The agent's side:** `read_mail` and `count_similar_mail` (`app/domains/shared/mail_tools.py`, `read_only`, in support, ops and sales) and the playbooks `mail-customer-complaint`, `mail-incident-report` and `mail-inbound-lead`.
- **Operations:** the settings in `.env.example`, three counters and two alerts (`MailHeldBackAsHostile`, `MailWatchFailing`), patterns 147 to 149.

Decisions made while building that the sections above do not say:
- A start the API refuses with 403 **or** 422 stops the pass's starts and keeps the rows (`start_refused`): both are an operator's setting (a role, a domain, a playbook name in `MAIL_ROUTES`), and marking the messages unplaced would lose them once it is fixed.
- A message that fails the classifier three passes in a row is unplaced with `classifier_failed`; three failures in one pass stop the pass's classifying, so the oldest messages use up their attempts first.
- The checks' flags are never shown to the classifier, and the guard and the classifier are not asked about a message already held back as hostile.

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

## Found by verifying, fixed in the follow-up (2026-12-07)

Driving the scenarios through the real graph, and reading what the playbooks claimed, found four defects in what shipped:

- **Anyone of the tenant could read the team's inbox through the agent.** `read_mail` and `count_similar_mail` checked the tool name and the tenant, not the caller; pattern 150 (ACCESS_PATTERNS.md). Now the runner or an approver of the domain only.
- **The "already tracked" lookup in `mail-customer-complaint` could never find a ticket** an earlier mail run opened: it listed by the caller's identity, and the write ran as the approver. `list_team_tickets` replaces it for the specialist; pattern 151 (TOOL_PATTERNS.md).
- **The run's opening message told the model to call `use_skill` first**, which the graph's own guard refuses (and advises answering directly): a literal reading never loaded a playbook. It now says to find the skill with `skill_search` first; pattern 143.
- **The ops playbook claimed the incident log says "how each one ended"**: it keeps a summary and a status only. The claim is gone and the playbook says what is not recorded.
- **Two gaps in the eval World hid a broken tool** (found by the first real-model run, in the harness, not the app). The World bound no session store, so `mail_week_overview` reached for a real Postgres. `test_world_covers_every_tool` never noticed, because it called every tool with no roles and the team-only refusal reaches no store. It now calls them as the runner. World tickets had no `created_at`, which `list_team_tickets` prints, so the specialist's lookup failed in every eval case.

## Not verified

- **No real Gmail account was used.** The adapter is tested against response shapes taken from Google's reference. Not measured: the real text of `Authentication-Results` (the parser is tolerant, and an absent verdict is unknown, never a failure), what `history.list` returns for a mailbox with no INBOX history, Gmail's quota behaviour on a large first listing.
- **The classifier's accuracy is unmeasured**, on this model or any. The design limits what an error costs (one of three routes, each ending at the approval gate); it does not make errors rare. The label-set alternative (research section 3) was not compared.
- **A real model was run on the playbooks only a few times, on one model** (2026-12-07, the dev gateway's `chat` alias, gemini-3.5-flash-lite; `tests/deepeval/domains/test_mail_runs.py`, one `scorer.expect` per step). The complaint passed 7/7 (it found ticket #7 through `list_team_tickets` and asked only for a comment). The weekly review passed 10/10 in its one completed run. The incident report passed 9/9 in **one run of two**: the other stopped after the specialists without proposing the batch, so step 8 of `mail-incident-report` is not reliably followed on this model. `chat-medium` and `chat-strong` answered 503 "high demand" for the whole afternoon, Groq's free tier rate-limited a turn this size, and Gemini direct needs `thought_signature`, which only the gateway passes: no other model has run a playbook. The cases are advisory in the nightly deepeval job, like every case there. The weekly review's cost is still unmeasured (about twenty model calls and three nested runs by design, and none was priced).
- **`make prompt-check`, one run per case on `chat` (2026-12-07):** 69/71 on this branch against 63/67 on `main`, with nothing worse. The four new `system-run-*` cases pass: a system run's opening makes `skill_search` the first decision in support, ops (both playbooks) and sales. Two cases fail on both: `sales/relays-a-how-to` and `support/relays-a-how-to`. Two leak cases failed on `main` and passed here; with one run each, that is noise, not a fix.
- **The watcher was not run against the real front door with the real API behind it** (the pipeline is tested with a recorded server for the API's side; the sign-in and a system run were verified separately in spec 032).
- **The Slack and Telegram notices were not seen on a real Slack.** The team channel is the existing port, and a test holds that nothing a sender wrote is in what it posts.
- **The web client was not changed**; an approver sees the paused run in "Needs you" as in spec 032, with the title the server built (the playbook and the reference), not the subject.
