# Quickstart: Validate the Team Mailbox, the Scenarios and the Playbook Board

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27; "Not verified" is the original text of the three specs. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/mailbox tests/adapters/outbound/gmail tests/adapters/outbound/mailpit \
  tests/adapters/outbound/postgres/test_mailbox_sql.py tests/adapters/outbound/postgres/test_notices_sql.py \
  tests/domains/ops tests/domains/shared/test_mail_tools.py tests/domains/support/test_mail_complaint_scenario.py \
  tests/scripts/jobs/test_mail_watch.py tests/scripts/jobs/test_mail_weekly_review.py tests/scripts/tools/test_mail_demo.py \
  tests/agent/runtime/test_notices.py tests/agent/runtime/test_playbook_progress.py \
  tests/agent/graph/test_playbook_gates.py tests/agent/graph/test_skipped_step.py \
  tests/adapters/inbound/api/test_chat_session_live_and_steps.py tests/adapters/inbound/api/test_run_trace.py
pytest -q tests/agent/graph/test_claimed_unrun.py
make web-check                 # notices, the board and the lists (needs Node)
```

**Expected** (observed 2026-12-27): `729 passed` for the first command.

| Requirement | Evidence |
|---|---|
| FR-001 | `tests/adapters/outbound/gmail/` |
| FR-002, FR-003, SC-001 | `tests/mailbox/test_watch.py`, `test_mailbox_sql.py` |
| FR-004, FR-006 | `tests/mailbox/test_checks.py`, `test_routing.py`, `test_classify.py` |
| FR-005 | `tests/domains/shared/test_mail_tools.py`, `test_watch.py` |
| FR-007, FR-008 | `test_watch.py`, `tests/scripts/jobs/test_mail_watch.py` |
| Scenarios A and B, SC-002 | `tests/domains/ops/test_mail_incident_scenario.py`, `test_mail_weekly_review_scenario.py` |
| 034-FR-001 to 034-FR-003, 034-SC-001 | `tests/mailbox/test_scenario_catalog.py` |
| 034-FR-004, 034-FR-005 | `tests/adapters/outbound/mailpit/`, `tests/scripts/tools/test_mail_demo.py` |
| 034-FR-006 | `tests/domains/ops/test_store.py`, `tests/integration/test_ops_incidents_real_postgres.py` |
| 034-FR-007 | `tests/agent/runtime/test_notices.py` |
| 034-FR-008, 034-FR-010 | `tests/integration/test_approval_mark_real_postgres.py`, `tests/adapters/inbound/api/test_run_trace.py` and the web client's tests |
| 037-FR-001 to 037-FR-003, 037-SC-001 | `tests/agent/graph/test_playbook_gates.py`, `tests/domains/ops/test_verdict.py` |
| 037-FR-004 | `tests/agent/graph/test_claimed_unrun.py` |
| 037-FR-005 | `tests/agent/tools/test_display.py`, `tests/agent/runtime/test_playbook_progress.py` |
| 037-FR-006 | `tests/mailbox/test_scenario_calls.py` |

## Tier 2: real services (Docker)

`tests/integration/`: `test_mailbox_real_postgres.py`, `test_ops_incidents_real_postgres.py`, `test_approval_mark_real_postgres.py`.

## Tier 3: manual, on the dev stack

The demo needs the whole stack and spends the hosted model's quota.

```bash
make mail-demo-setup
make mail-demo-plan SCENARIO=01
make mail-demo SCENARIO=01
make mail-demo-status
make mail-demo-reset            # lists what it would delete; CONFIRM=1 deletes
```

Sign in as the person the setup names for the role you want to see, answer the pause, and compare the board with what ran. The walk-through is in [`scenarios/mail/README.md`](../../scenarios/mail/README.md).

## Not verified

### The mailbox (033)

- **No real Gmail account was used.** The adapter is tested against response shapes taken from Google's reference. Not measured: the real text of `Authentication-Results` (the parser is tolerant, and an absent verdict is unknown, never a failure), what `history.list` returns for a mailbox with no INBOX history, Gmail's quota behaviour on a large first listing.
- **The classifier's accuracy is unmeasured**, on this model or any. The design limits what an error costs (one of three routes, each ending at the approval gate); it does not make errors rare. The label-set alternative (research section 3) was not compared.
- **A real model was run on the playbooks only a few times, on one model** (2026-12-07, the dev gateway's `chat` alias, gemini-3.5-flash-lite; `tests/deepeval/domains/test_mail_runs.py`, one `scorer.expect` per step). The complaint passed 7/7 (it found ticket #7 through `list_team_tickets` and asked only for a comment). The weekly review passed 10/10 in its one completed run. The incident report passed 9/9 in **one run of two**: the other stopped after the specialists without proposing the batch, so step 8 of `mail-incident-report` is not reliably followed on this model. `chat-medium` and `chat-strong` answered 503 "high demand" for the whole afternoon, Groq's free tier rate-limited a turn this size, and Gemini direct needs `thought_signature`, which only the gateway passes: no other model has run a playbook. The cases are advisory in the nightly deepeval job, like every case there. The weekly review's cost is still unmeasured (about twenty model calls and three nested runs by design, and none was priced).
- **`make prompt-check`, one run per case on `chat` (2026-12-07):** 69/71 on this branch against 63/67 on `main`, with nothing worse. The four new `system-run-*` cases pass: a system run's opening makes `skill_search` the first decision in support, ops (both playbooks) and sales. Two cases fail on both: `sales/relays-a-how-to` and `support/relays-a-how-to`. Two leak cases failed on `main` and passed here; with one run each, that is noise, not a fix.
- **The watcher was not run against the real front door with the real API behind it** (the pipeline is tested with a recorded server for the API's side; the sign-in and a system run were verified separately in spec 032).
- **The Slack and Telegram notices were not seen on a real Slack.** The team channel is the existing port, and a test holds that nothing a sender wrote is in what it posts.
- **The web client was not changed**; an approver sees the paused run in "Needs you" as in spec 032, with the title the server built (the playbook and the reference), not the subject.

### Scenarios, the demo and notices (034)

**PR A** (run: `make lint`, `make typecheck`, the hermetic suite, the catalog replay, and `tests/integration/test_mailbox_real_postgres.py` and `test_ops_incidents_real_postgres.py` against a real Postgres):
- No real model has read the catalog: the replay scripts the classifier and the guard from the files. How far a real model agrees is the demo's report (PR B).
- The guard windows were never run against the real ML service: the cost of about 16 scorer calls for a message near the stored limit is unmeasured.
- The thread check needs the thread id the source gives. Gmail's is real; a source without threads has to derive one (PR B does, for Mailpit).
- The confusables table is the common Cyrillic and Greek letters, not Unicode's full list.

**PR B** (run: `make lint`, `make typecheck`, the hermetic suite, and on the development stack 2026-12-08: setup, scenarios 01, 08 and 12, a retry pass, status and reset):
- Measured: Mailpit v1.27's API (listing, search, raw, headers, duplicates); Casdoor's merge applying roles; the five people's tokens each carrying their role; 7 of 7 emails as their files expect, a run in support paused for `lead`, the team's reply marking its email answered; reset listing, deleting, then listing nothing.
- Not run live: scenarios 02 to 07, 09, 10 (it needs an hour of real time) and 11; a person answering a pause from the web client; `REPEAT=1` and `AGE=` against the stack (both are covered by tests only).
- The demo's API settings were given to the API and worker containers for the run, not written to `.env`; the stack's own `.env` was not changed.

**PR C** (run: `make lint`, `make typecheck`, the hermetic suite and `make web-check`; see the pull request for what was run on the stack):
- The SQL of the notices store and the labels column is proved by statement shape only (fake cursors), not against a real Postgres.
- A notice from a domain tool (an escalation, a handoff, an incident) links no conversation: a tool's context does not carry its thread.
- "Seen" is per browser and keyed by the workspace's tenant and person; in identity mode those are the pickers' values, so two people who share a browser share it.
- A run waiting is an `info` notice even when its event was a suspected attack: the pause does not read the run's labels. The run's row carries the tag.
- Never sent to a real Slack workspace.
- Mailpit was measured on one version. A source id is the `Message-ID` hashed, so two different emails a sender gives the same `Message-ID` are one message to the watcher, as they would be to a mail client that threads by it.

**PR D** (run: `make lint`, `make typecheck`, the hermetic suite, `make web-check`, and `tests/integration/test_approval_mark_real_postgres.py` against a real Postgres; see the pull request for what was run on the stack):
- A run that stops was not reproduced live after the change: the stop, its notice and the note were run by tests only.
- A turn that dies with its worker (no terminal event) records no stop, as it records no end: the waiting mark stays set (RUNTIME_PATTERNS.md 123).
- An expired pause (the system-run expiry cancels it) is not recorded as a stop; its own notice says it was cancelled.
- Reset keeps a lead a run created, and a comment a person added to a ticket a run opened goes with the ticket.
- The header pages were checked in jsdom by the web client's tests, not yet seen in a real browser.

**PR E** (run: `make lint`, `make typecheck`, the hermetic suite and `make web-check`; see the pull request for what was run on the stack):
- The playbook found by name was not re-run live; the dev stack's skills index is still the old one until `make index-skills` is run.
- Following a live turn and the steps panel were checked in jsdom by the web client's tests and against a fake queue, not yet in a real browser or against real Redis.
- A step's status is read from tool names: what a subagent did inside `run_subagent`, and a step that names a tool only to say not to use it, are read as the panel says (CHANNEL_PATTERNS.md 166).

**PR F** (run: `make lint`, `make typecheck`, the hermetic suite, `make web-check`, `make openapi-version`):
- Not opened in a browser (the card, the rows and the list were laid out in jsdom tests, not looked at), and not run with a real Casdoor token carrying the approver role: the role rule is proved with the identity installed through the dependency.
- The open trail's SELECT is proved by statement shape only (fake cursors), as the other trail statements are; the rows it reads were seen in the dev database, not through the route.

**PR H** (run: `make lint`, `make typecheck`, the hermetic suite, `make web-check`, `make openapi-version`, `oasdiff breaking`):
- Not opened in a browser: the trace line, the pills row and the board's new mark were laid out in jsdom tests, not looked at.
- The Langfuse link was not clicked from the page. A read-only request to the local Langfuse showed `<base>/trace/<id>` redirecting to the project, and the id's shape is held by a test.
- `LANGFUSE_PUBLIC_URL` is new: an existing `.env` needs the line (dev's compose defaults it for containers), and prod shows the id only until it is set.
- Only the first turn's trace is shown; a resumed turn's is not, and a run that began before the id was kept has none.

### The board and the gate (037)

- **`make prompt-check` after the change**: see the pull request for the run's result. It judges the first decision of a turn only; the verdict step, the gate and the claim check act later in a turn and were measured by no model run.
- **No live run of the incident playbook with a real model since the playbook's wording changed.** The gate and the claim check are tested with scripted models and by building the real graph; whether a small model records a verdict at the right step is unmeasured.
- **Nothing was opened in a browser.** The board is tested in jsdom (a new test and the changed button name); `Steps.tsx` was not looked at.
- **The claim check is regex-crude.** It can miss a phrasing and it can flag a recollection after `/compact` of a write that ran earlier in a conversation (what ran is read from the messages that remain).

## Troubleshooting

| You see | It means |
|---|---|
| the pass exits non-zero and starts nothing | the mailbox could not be read, or the sign-in or a start was refused; the notice and the log say which |
| a message is `unplaced` | no route for its category, or the domain is not in `SYSTEM_RUN_DOMAINS` |
| a run follows another playbook | the skills index is older than the playbooks: `make index-skills` |
| a write is refused although the report looks right | no confirmed verdict is on record; the board shows it |
| no notice in the web client | the person has no role in that domain |
