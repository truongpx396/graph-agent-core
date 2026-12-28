# Implementation Plan: The Team Mailbox, Its Scenarios and Notices, and the Playbook Board

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Tasks**: [tasks.md](tasks.md)

**Status**: assembled 2026-12-27. The summary, the structure and the complexity table are new; the rest is the original text of the three specs, with 034's part numbers kept because other documents cite them.

## Summary

One pass of a cron-callable job lists, stores, checks, classifies and routes a message, then asks the API to start a system run. Code decides everything that can hurt: what is hostile, which domain, whether autonomy may be asked
for. The model gets one call with no tool to pick a category, and later works the item as an ordinary attended run.

## Project Structure

```text
app/ports/outbound/{mail,notices}.py
app/mailbox/{checks,classify,routing,watch}.py      # the pipeline: application code over the ports
app/adapters/outbound/gmail/                        # the read-only source
app/adapters/outbound/mailpit/                      # the demo's source, development only
app/adapters/outbound/postgres/mailbox.py
app/domains/shared/mail_tools.py                    # read_mail, count_similar_mail
app/domains/ops/{mail_review,verdict}.py            # the week's tools; the verdict and its gate
app/domains/{support,ops,sales}/skills/mail-*/      # the playbooks
app/agent/graph/playbook_gates.py                   # refuses a batch a gate does not allow
scripts/jobs/{mail_watch,mail_weekly_review}.py
scripts/tools/mail_demo.py, make/maildemo.mk
scenarios/mail/                                     # the catalog
web/src/features/                                   # notices, system runs, the board
```

## The watcher and the playbooks (033)

### What was built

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

### Found by verifying, fixed in the follow-up (2026-12-07)

Driving the scenarios through the real graph, and reading what the playbooks claimed, found four defects in what shipped:

- **Anyone of the tenant could read the team's inbox through the agent.** `read_mail` and `count_similar_mail` checked the tool name and the tenant, not the caller; pattern 150 (ACCESS_PATTERNS.md). Now the runner or an approver of the domain only.
- **The "already tracked" lookup in `mail-customer-complaint` could never find a ticket** an earlier mail run opened: it listed by the caller's identity, and the write ran as the approver. `list_team_tickets` replaces it for the specialist; pattern 151 (TOOL_PATTERNS.md).
- **The run's opening message told the model to call `use_skill` first**, which the graph's own guard refuses (and advises answering directly): a literal reading never loaded a playbook. It now says to find the skill with `skill_search` first; pattern 143.
- **The ops playbook claimed the incident log says "how each one ended"**: it keeps a summary and a status only. The claim is gone and the playbook says what is not recorded.
- **Two gaps in the eval World hid a broken tool** (found by the first real-model run, in the harness, not the app). The World bound no session store, so `mail_week_overview` reached for a real Postgres. `test_world_covers_every_tool` never noticed, because it called every tool with no roles and the team-only refusal reaches no store. It now calls them as the runner. World tickets had no `created_at`, which `list_team_tickets` prints, so the specialist's lookup failed in every eval case.

### Constitution check

- **II, approval (non-negotiable):** unchanged and exercised. No write or outward tool is added. Both new tools are `read_only`; a run's writes wait for an approver; the watcher never asks for autonomy for a message the checks doubt. The classification can only lower autonomy (FR-006).
- **I, tenant isolation (non-negotiable):** FR-002. The watcher serves the one tenant the operator names (`MAIL_WATCH_TENANT`).
- **III, typed tools:** two fixed, typed, read-only tools; the playbooks are skills.
- **IV, exactly-once (non-negotiable):** FR-003 and the unique key; the start is idempotent by the reference (specs/032).
- **V, bounded, observable failure:** FR-007, a timeout on every call, an alert on a held-back message and on a failed run.
- **VI, untrusted content:** FR-005; the whole mail is untrusted data and the design never trusts the classifier.
- **VII, tests:** the checks, the router, the pipeline, the adapter (against recorded responses) and the tools are hermetic; the SQL runs against a real Postgres.
- **VIII, honest gaps:** "Not verified" below.

## Scenarios, the demo and what the team sees (034)

Part 1, the catalog, is in [contracts/mail-scenarios.md](contracts/mail-scenarios.md).

### Part 2: the gaps the catalog found, and their fixes (PR A)

Each was found by writing the case first and reading what the code would do with it.

| Gap | What happened | Fix |
|---|---|---|
| **Incidents were shared by every tenant** | `ops_incidents` had no tenant, and `list_recent_incidents` read every row. The mail incident playbook writes customer-mail references and sender domains into them, so one tenant's ops people could read another tenant's mail-driven incidents. | `postgres-init/34-ops-incidents-tenant.sql` adds `tenant`. Every read, the resolve and the MCP server filter on it. A row written before the change has none and is shown to no tenant (the operator assigns it: the script says how). |
| **The guard read about a tenth of the message** | The watcher sent it the first 4,000 characters, and the guard model reads 512 tokens (about 2,000). An instruction after that point was never screened. The agent then read it through `read_mail`. | The pattern layer reads the whole stored text. The model reads it in windows of 1,500 characters that overlap by 200, and stops at the first hit. |
| **Hidden HTML text reached the model** | A `display:none` or zero-size block is invisible to a person and was kept in the stored text. That is a way to write to the model alone. | The parser drops text a reader cannot see and flags `hidden_text` (weight 1: a newsletter's hidden preheader is common and harmless alone). |
| **Zero-width and direction characters were kept** | A zero-width space inside a word hides it from a pattern and from the guard. A right-to-left override makes `exe.pdf` read as `fdp.exe`. | They are removed from the stored text. When they sat inside a word they flag `obfuscated_text` (2). In an attachment's name they flag `risky_attachment`. |
| **Lookalikes in other scripts were missed** | `оrbitly.example` with a Cyrillic `о` (sent as `xn--…`) was not compared after decoding. | The domain's labels are decoded from punycode, and common Cyrillic and Greek lookalikes are mapped before the comparison. |
| **Automatic mail started runs** | An out-of-office reply, a bounce or a bulk mailing was classified and could start a run, and it cost a classifier call. | RFC 3834's `Auto-Submitted`, `Precedence: auto_reply/bulk/junk`, `X-Autoreply`/`X-Autorespond`, a delivery report or a `mailer-daemon`/`postmaster` sender marks it `auto_generated`. It is **skipped** with reason `automatic`, unless the checks hold it back first (a spoofed bounce with an attachment is an alert, not a skip). A message only on a mailing list (`List-Id`) is not automatic: a team inbox that is a group gets that header on everything. |
| **A new sender in someone else's thread was not noticed** | A reply in a real customer's thread from a different domain asking to change bank details looked like a first-time sender at most. | History flag `thread_new_sender` (1): the thread's earlier messages came from another domain. With the pressure words it is suspicious. |
| **The display name was thrown away** | "Orbitly Billing" `<billing@freemail.example>` passes authentication: most phishing does. | The display name is kept on the message (never stored). `display_name_mismatch` (1) when it names a known domain and the address is not from it. |

#### Kept as known gaps, with the reason

- **One run per message, not per conversation.** A customer who corrects themselves five minutes later starts a second run. Joining them needs a way to add a turn to an existing system run, which specs/032 did not make. That's a design change for its own spec.
- **A colleague's forward.** "Fwd:" from a known domain has the colleague as its sender. The customer inside is read by the model but not checked.
- **Calendar invites** are classified like any message. An invite from a customer can be a lead, so they are not skipped.
- **The guard model itself.** A window that the model scores below the threshold passes. The second line of defence is unchanged: framing the text as untrusted, and the approval gate.

### Part 3: the demo (PR B)

**Mailpit** is the inbox: a local mail server that accepts anything on port 1025, with a web inbox on 8025 and a REST API. It runs in the dev stack under the `mail-demo` profile, so it never starts with the rest.

**`MAIL_SOURCE=mailpit`** selects a mail source over Mailpit's API. It is the same read-only port as Gmail's. Bootstrap **refuses it unless `ENVIRONMENT=dev`**, so a production deployment can't be pointed at a mail sink by a setting. Mailpit has no threads and no Sent folder:
- **Threads:** the thread is the first id of `References`, else `In-Reply-To`, else the message's own id.
- **Sent:** a message from the mailbox's own address counts as sent.

**Personas.** `make mail-demo-setup` adds these people to the `ecorp` organization in the file `front-door-bootstrap` writes (Casdoor watches and merges that file). It was a `maildemo` organization of its own until Part 5: its people could not read ecorp's data, which the people who answer the runs need. The organization and its chat API application are written only if the file lacks them, so ecorp's own application keeps the addresses the bots sign in at; a role is added to, never replaced.

| Person | Role | Shows |
|---|---|---|
| `mail-watcher` | `system-runner` | the service account: starts runs, answers none (constitution 5.0.0) |
| `lead` | `team-approver` | answers every team run |
| `oncall` | `ops-approver` | answers ops runs only |
| `reader` | `team-reader` | reads, cannot answer |
| `outsider` | none | refused the team's runs and the mail tools |

Setup prints each person's initial password, except the service account's: the demo reads that one from the init file and hands it to the pass, never to the screen. It then signs in as each person and checks the token carries the expected role (Casdoor's merge was measured for users, pattern 103; it was measured for roles on 2026-12-08, and the check stays because it is the only thing that tells a role that did not arrive from a person without one). The init file keeps what another command added, so `front-door-bootstrap` and the demo can both write it (pattern 103). Setup prints the `.env` lines, added to what `.env` already says; it does not write `.env`.

**Commands** (`scripts/tools/mail_demo.py`, one make target each):

| Command | What it does |
|---|---|
| `mail-demo-setup` | Personas, roles, Mailpit, and the `.env` lines; safe to re-run |
| `mail-demo-list [BY=domain\|group] [COVERAGE=1]` | The catalog, grouped as asked, or the domain × outcome matrix |
| `mail-demo-plan SCENARIO=…` | The expected story, and the settings the stack is missing for it |
| `mail-demo SCENARIO=…\|DOMAIN=…` | Sends the emails over SMTP, runs the passes, and prints expected against actual plus the links. A new message id each time, so it repeats. `REPEAT=1` sends the same id again, and `AGE=3d` backdates |
| `mail-demo-pass` | One watcher pass and nothing sent: the retry |
| `mail-demo-status [REF=…]` | Per message: checks, route, the run's state and who may answer, and the link |
| `mail-demo-reply REF=…` | A team reply in that message's thread |
| `mail-demo-reset [CONFIRM=1] [TENANT=…]` | Lists, then deletes, what the demo made in its tenant (`TENANT=maildemo` clears the old organization's) |

**There is no rewind.** A message's status only moves forward (specs/033). Retrying means sending again, so the demo can't teach a habit that would be unsafe on the real watcher.

**The pass** is the real job, `scripts/jobs/mail_watch.py --json`, with the scenario's watcher settings and the service account, calling the API **through the front door** (its address is the token's audience; `CHANNEL_API_URL` may name the API's own port, which identity mode refuses). `ENVIRONMENT` is never set by the demo: it comes from `.env`, so bootstrap's refusal still means something.

**Time.** The replay moves a clock at an `age` step. The demo lays the scenario out to end now: each email's `Date` is where its step falls on that clock, so the checks that read dates (a thread's earlier mail, a burst within an hour) see what the file wrote. The API's hourly cap counts real time, so a scenario about it (10) stops at the wait and says to run `make mail-demo-pass` after it.

**Reset** deletes what the demo made and nothing else of the tenant it shares (Part 5):
- Mailpit's messages;
- the demo mailbox's `mail_items` and `mail_cursors` (`team@orbitly.example`, the catalog's);
- the runs that mail started (their thread ids derive from it): conversations, checkpoints, ratings and their notices;
- what those runs wrote, found by the tool calls made in them (`tool_call_dedup`, then each write's `tool_call_id`): tickets and their comments, lead notes, follow-ups and incidents.

A lead a run created is kept: a lead records no tool call, so it cannot be told from one a person made. Reset refuses to run unless `ENVIRONMENT=dev`, and checks every table has its tenant and, for what a run wrote, its `tool_call_id` column before it counts or deletes anything (a database that has not had `make appdata-migrate` is refused, not half-emptied). It does not touch the cost meter, traces, the Redis queue's claims or Casdoor.

### Part 4: where the team sees what the system did (PR C)

**Notices** are one more sink of the team channel. Every `team_channel.post` that names a tenant is also kept for the web client. That covers the watcher's alerts and digest, a team run waiting or cancelled, escalations, handoffs and incident posts, and any later kind gets it for free.
- `post` gains a `severity` (`info` or `critical`) and the `thread_id` it is about. The watcher's held-back alert is `critical`, and so is the digest of a pass that could not do its work (the mailbox unread, the sign-in or a start refused): mail is waiting and nobody is handling it. Everything else is `info`.
- **Slack keeps getting them.** Every post that names a tenant already reaches that tenant's Slack connectors for its domain (specs/029, the Connectors page); a notice adds nothing there but its severity, shown as a marker on a critical one, and a link to the conversation in the web client when the notice is about one. Slack and the web client say the same thing.
- A notice is kept 30 days. Its text is what was posted, which for the watcher is closed words and references only (specs/033).
- **Who sees one:** people of the tenant who hold a reader or approver role in the notice's domain. A notice with no domain (the mailbox's own) is seen by people with such a role in any shared domain. Anyone else sees none: default-deny, as for the conversations themselves (specs/031).

**The sidebar** (Part 5 moved the first two to the header):
1. **Needs you** (top): the pauses waiting for this person, as before.
2. **Notices** (top, under it): critical first, newest first, with a count of the ones not yet seen (red when one is critical) and "Mark all seen". "Seen" is kept in the browser, so nothing is written for a glance. A notice about a conversation opens it.
3. The domain picker and brief, as before.
4. **System runs**, where "Needs you" used to be: the team's runs a pipeline started, from every domain. Each shows its playbook and reference, its domain, whether it waits for an answer, and its tags; the waiting ones and suspected attacks come first. The list is read again every minute, as the approvals are, since nothing on the page starts a run.
5. Conversations: a person's own and the shared ones a person started. System runs are no longer mixed in.

**Tags.** A system run's labels are kept on its conversation (`postgres-init/35-chat-sessions-labels.sql`) and shown on its row:

| Tag | Style |
|---|---|
| `suspected_attack` | red, "Suspected attack" |
| `urgent` | amber |
| `unknown_sender` | outline |
| `has_attachment` | outline |
| `needs_reply` | outline |
| `routine` | not shown |

Each tag's tooltip says what it means. A tag comes only from the closed vocabulary (specs/032), so no sender text can reach a row. A label this build of the web client does not know is shown in its own words. The tags are on a pause in "Needs you" too, when it is a run's.

**A conversation's address.** `#/c/<domain>/<thread>` opens one conversation; it is what a Slack notice links to (with `PUBLIC_WEB_URL` set). It is followed once the person's list and the domains are known, then cleared, and it survives a sign-in. A domain the deployment does not have is ignored. A conversation not in the person's list opens read-only on screen, and the server decides what they may actually do.

### Part 5: a run that stops says so, the header holds what asks for the person, and the demo lives in ecorp (PR D)

**Found on the dev stack, 2026-12-08.** A support run's router chose the strong model; it answered 503, then timed out, and the fallback had four seconds of the turn's sixty left. The turn ended on an error event on the results stream, which nobody reads for a run, and nothing was recorded: the run's conversation showed the server's opening instruction as if a person had typed it, and no answer. Nothing more would happen to it.

**A stopped turn is recorded on its conversation.** `chat_sessions.stopped` (`postgres-init/37-chat-sessions-stopped.sql`) says why the last turn ended before it finished: `timeout`, `cancelled` or `error` (the person-facing kind of the error event, never its text). It is written in the same statement as the waiting mark at the turn's end (`set_turn_end`), cleared when a turn starts, and left unset when the checkpoint says the run paused (a pause is waiting, not stopped) or cannot be read. A session says `stopped`.

**A team run's stop is told to the team.** The worker, after publishing a turn's error event, hands it to `approval_hints.announce_stopped`: for a conversation created as the team's, a **critical** notice on the team channel with the run's title, what happened and what to do ("an approver can open it and send a message to continue it"). It reaches the notices and the tenant's Slack connectors like any post. A stop a person asked for (`cancelled`) and a person's own conversation are told to nobody: they saw it. A notice that cannot be posted is counted (`agent_system_run_total{outcome="stop_notice_failed"}`) and never fails the turn.

**The web client:**
- **The header** holds the pages: Chat, Needs you, Notices, Connectors (`#/needs-you`, `#/notices`). Needs you shows the count of pauses waiting; Notices the count not yet seen, red when one is critical. The sidebar keeps the domain, its brief, System runs and the conversations. Choosing a pause or a notice's conversation shows the chat. The pauses and notices are read once, by the app, so the counts and the browser notification for a new pause work on every page.
- **System runs:** a stopped run says "Stopped: timed out" (or "failed", "stopped by a person") in red, after the waiting ones; the heading counts both.
- **The conversation:** a stopped run shows, above the composer, why it stopped and that nothing more happens on its own; someone who may send is told to send a message to continue it, a reader that an approver can. It is not shown once something happens in the conversation on this page.
- **A run's opening** is the server's instruction to the agent ("System run: find the … skill"), not something a person said. The transcript shows it as a card, "Started by the pipeline", saying the playbook, the item and its flags (`origin: "system_run"` on a `system` message, with the three as parts in `start` since contract 4.20.0, so the card can set the playbook and the item as code and the flags as tags). Only a thread id the system-run route derives is read this way, and only the exact form `first_message` builds with labels from the vocabulary: a person cannot make their message look like the pipeline's.

**The demo lives in ecorp** (Part 3): its people read ecorp's data, which the people who answer the runs need. Setup and reset were changed so that sharing the tenant is safe.

**The turn's limit can be raised on the containers.** `REQUEST_TIMEOUT_SECONDS` and `AGENT_WORKER_RECLAIM_IDLE_SECONDS` were not passed to the containers, so a longer limit in `.env` reached host processes only. They are passed now (dev and prod, Settings' defaults); raise them together (the reclaim idle must exceed the limit times 1 + `UNATTENDED_MAX_DECLINE_ROUNDS`, plus 30 s).

**A strong model can be capped by the operator:** `ROUTER_MAX_TIER=medium` (with `MEDIUM_CHAT_MODEL` set) routes no turn above the medium model; nothing in this part changes that, but it is what to set when the strong model is unreliable.

### Part 6: a run follows its own playbook, and the team can watch it and its steps (PR E)

**Found on the dev stack, 2026-12-08** (Langfuse trace `89f13d19`). A complaint run searched its playbook by name and got `support-tier1-triage`: the skills' search index had been built before the `mail-*` playbooks existed, so the agent followed generic triage. Its context carried a page about another product's skills, found by searching the documents with the run's opening. And the person watching the run's conversation saw nothing until it paused.

**A playbook asked for by its exact name is found on disk** (`skill_search`), first, whether or not the index has it; `agent_skill_found_by_name_total{indexed="no"}` says the index is older than the skills (RETRIEVAL_AND_MODEL_PATTERNS.md 164).

**A run's opening is not a question.** Nothing searches the documents with it, and the answer cache neither reads nor writes it: two runs of one playbook differ only in their reference, so a cached answer would have been another item's (164).

**Someone who did not start a turn can watch it.** `GET /chat/sessions/{thread_id}/live` names the turn a worker is running in a conversation, for anyone who may read it, and the web client follows its events from the first, on opening a conversation and, while a team conversation is open and quiet, after 5 s and then less often (up to once a minute) for as long as nothing starts. A job still in the queue is not named, so a reader never withdraws it (RUNTIME_PATTERNS.md 165).

**A playbook's steps are shown beside the context ring.** `GET /chat/sessions/{thread_id}/steps` returns the playbook's numbered steps, read from the skill on disk, each with the domain's tools it names and what the calls so far show: done (one ran), waiting (in the pause), declined, skipped (the turn ended and none ran), not yet, or not tracked (it names no tool). A run that loaded another playbook says so. A call answered without running is marked (`NOT_RUN`) so a declined one is never counted as done (CHANNEL_PATTERNS.md 166).

### Part 7: a paused run shows its steps, its card says which mail it is about, and its approval and list rows can be read (PR F)

**Found on the dev stack, 2026-12-10** (a Langfuse trace of a mail-incident-report run). The run took several steps and paused for an approval; the team's page showed the start card and "Waiting for your approval" and nothing between. The steps were in the database (an open `answer_trails` row of 3 to 11 steps for each paused `sysrun:` conversation); no route returned them. The card named its item as `mp9a55f457d16755c507d5c61cdd3f7b`, which tells a person nothing about the message.

**The open trail comes with the pause** (`pending_approval.trail`, read without removing it) and **the card names the mail** (`start.mail`: subject, sender, `received_at`) for a person who may read the team's mail (the rule `read_mail` applies). Both optional, API 4.22.0; the rules and the gaps are docs/CHANNEL_PATTERNS.md 173.

**Decisions.** The mail text is shown, which the mail module had kept out of every notice, log and count (`app/mailbox/watch.py`: a report holds no subject, sender address or body); the card is the exception, only to the people `read_mail` already serves, only at read time, as cleaned text said to be the sender's, and never in anything the agent or a notice carries. The approval card lays a call's free text out as labelled rows (`ApprovalItem.fields`, for the nine tools of ops, support and sales that carry a message or a reason), and the "System runs" list shows each run as a card with a state edge and a pill. Only the run's own message is shown, not a list of related ones: a thread or similar-mail list is a new store query and a new decision about what a card may show.

### Part 8: the lists name a run by its mail, and a notice is laid out (PR G)

**Asked by the team after Part 7** (2026-12-10): the System runs list and Needs you still showed `mail-incident-report · mpbd9b88…`, the notices were one flat sentence, and a run's card did not say which team's assistant it belonged to.

**What it is.** `mail_subject` on `GET /chat/sessions` and `GET /chat/approvals` (API 4.24.0, optional), for a caller who may work the team's mail in the run's domain, by the rule the card in Part 7 uses and from the same store (`MailStore.subjects`, one read for the list); the System runs list and Needs you show it where the reference was (Needs you keeps the reference beside it); a domain tag on each run card; and a notice laid out by what it says, with its mail's subject joined from the person's own list so that no notice carries a subject. Rules and gaps: docs/CHANNEL_PATTERNS.md 178.

**Decision.** The subject is added at read time, never written into a title, a notice or anything an agent reads: a stored title is visible to every reader of a shared conversation, and the notice text goes to Slack. Rejected: putting the subject in the run's title (it would reach readers who may not read the mail), and a subject on the notice row (the same, plus the team channel).

### Part 9: the board counts every step, a run's card carries its trace, and the lists keep the title whole (PR H)

**Asked by the team after Part 8** (2026-12-10): the board's button said "3/4" over six steps, the steps with no tool had no mark, the System runs list lost its title to a state pill, and a run's trace took a search to find.

**What it is.** A count over every step, said in one sentence ("4 of 6 steps done · 3 verified by a tool, 1 judgment, unverified") with its own mark for a judgment step the run is past; the trace id of the run's first turn on its start card, with a link when `LANGFUSE_PUBLIC_URL` is set (`trace_id`, `trace_url`, API 4.25.0, optional); a run's state on its own row in the list. Rules and gaps: docs/CHANNEL_PATTERNS.md 179.

**Decision.** `LANGFUSE_PUBLIC_URL` is its own setting: `LANGFUSE_HOST` is the address the app reaches Langfuse at, which in a container is not one a browser can open. Rejected: counting only tracked steps (the confusing "3/4"), and ticking a judgment step as verified (nothing can verify it).

### Constitution check

- **I, tenant isolation (NON-NEGOTIABLE):**
  - Incidents gain the tenant they lacked.
  - Notices are written and read with the tenant in the statement, and the audience check is default-deny.
  - The demo works in one tenant; reset names the tenant in every statement and deletes only rows the demo's mailbox, its runs' threads or their tool calls mark as its own.
  - Watching a turn and reading a playbook's steps are reads behind the transcript's boundary (`sessions.authorize`); the stream a live turn names checks the same again, and the steps carry only titles and tool names from the skill on disk.
- **II, approval (NON-NEGOTIABLE):** no new write tool. The demo starts runs as the service account through the API, like the real watcher, and **never answers a pause**: a person does that in the web client.
- **IV, exactly once:** unchanged. A message still moves forward only, and the demo cannot rewind one.
- **V, failure policy:**
  - Recording a notice never raises: it is another sink of a post that already never raises.
  - Recording a turn's stop is the waiting mark's write, bounded and counted as before; a stop notice that fails is counted and never fails the turn.
  - A guard window that cannot be screened is not a flag (`moderation` fails open, as before).
- **VIII, honest gaps:** "Kept as known gaps" above, and "Not verified" below.

## The board, the gate and the guard (037)

### The rules (Constitution check)

- **II (approval).** A gate refuses; it never approves. `log_incident` and `post_to_team_channel` are the same `mutating`/`outward` tools as before and wait for an approver after a confirmed verdict. `record_verdict` is `read_only` because it writes nothing outside the conversation; it is on the ops allow-list and nowhere else.
- **III (typed tools).** `record_verdict` has an `args_schema` with the verdict as a `Literal` and a non-blank evidence string (its length is not capped: nothing reads it back except the model and the trace, and it is not on the board).
- **IV (exactly once).** Unchanged: no new write tool.
- **V (bounded).** The board shows at most six calls per step; subjects are the existing bounded, scrubbed ones. Two counters: `agent_playbook_gate_total{playbook}` and `agent_claimed_unrun_total`.
- **VI (untrusted content).** The board shows a tool's label and the subject its display chose (never a note's or a mail's body); the verdict's evidence is not shown on the board. A claim check reads the model's answer, not a sender's text.
- **VII (tests).** See "Held by" in each pattern.

### Rollout

Nothing to configure. A deployment that has the incident playbook gets the gate with the new build; a run already paused keeps its card, and its later batch is judged by the new rule. `agent_playbook_gate_total` rising for one playbook says the model keeps proposing what its rules forbid.

### Size

One change by the requester's choice, above the 1,000-line ceiling of CLAUDE.md (about 1,400 hand-written lines before this document, 786 of them tests; `openapi.json` and the generated web types are another 143). The commits are an order to read in: (1) the board, API 4.23.0 and the web client; (2) the gate, `record_verdict` and the claim guard; (3) the scenarios' `calls`, the playbook's wording; (4) this spec and the patterns.

## Complexity Tracking

| Deviation | Why | Simpler alternative rejected because |
|---|---|---|
| A model reads hostile mail to classify it | a label set needs a labelled dataset and cannot read "urgent" | it has no tool, its answer is a closed set, and it chooses only a domain and a playbook |
| The mail's body is stored | no worker may hold a mailbox credential | reading Gmail from a tool would give every worker one |
| A gate beside the approval | a card does not show the reasoning, and a prompt rule was talked past | a line in the prompt was there and failed |
