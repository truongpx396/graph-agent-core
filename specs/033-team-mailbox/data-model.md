# Data Model: The Team Mailbox, Its Scenarios and Notices, and the Playbook Board

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from the code and the schema scripts.

## 1. Tables

| Table or column | Script | What it holds |
|---|---|---|
| `mail_items` | `postgres-init/32-mail-items.sql` | one message for each (tenant, mailbox, message id): the headers the checks need, the bounded body, attachment names, flags, risk, category, labels, route, status, attempts |
| `mail_cursors` | the same | where the last listing stopped |
| the thread and the reply mark on `mail_items` | `postgres-init/33-mail-items-replies.sql` | whether the mailbox answered |
| `ops_incidents.tenant` | `postgres-init/34-ops-incidents-tenant.sql` | the owner an incident lacked |
| `chat_sessions.labels` | `postgres-init/35-chat-sessions-labels.sql` | the tags of a run |
| `team_notices` | `postgres-init/36-team-notices.sql` | what the team channel posted, kept 30 days |
| `chat_sessions.stopped` | `postgres-init/37-chat-sessions-stopped.sql` | why the last turn ended early: `timeout`, `cancelled`, `error` |
| `answer_trails` | `postgres-init/38-answer-trails.sql` | the steps of each answer |

## 2. A message's status

`new` → `ready` → `routed`, or `alerted` (hostile), `unplaced` (no route, or the classifier failed three times), `skipped` (automatic, or the mailbox's own). It moves forward only.

## 3. The checks (`app/mailbox/checks.py`)

| Weight | Flags |
|---|---|
| 3 | `injection_text` |
| 2 | `auth_failed`, `lookalike_sender`, `link_mismatch`, `risky_attachment`, `obfuscated_text` |
| 1 | `reply_to_differs`, `first_sender_pressure`, `volume_spike`, `hidden_text`, `thread_new_sender`, `display_name_mismatch` |
| 0 | `auto_generated` |

From 2 a message is `suspicious`; from 4 it is `hostile`.

## 4. The verdict and the gate

| Type | Values |
|---|---|
| verdict (`app/domains/ops/verdict.py`) | `confirmed_ours`, `confirmed_vendor`, `already_tracked`, `unconfirmed`, `contradicted` |
| `PlaybookGate` (`app/ports/outbound/domains.py`) | a playbook, the tools it holds back, and a check over the calls that ran |

The board's step has a title, an optional `when`, the state of each tool it names and up to six calls.

## 5. Settings

| Group | Settings |
|---|---|
| the pass | `MAIL_WATCH_TENANT`, `MAIL_WATCH_MAILBOX`, `MAIL_WATCH_USERNAME`, `MAIL_WATCH_PASSWORD`, `MAIL_WATCH_MAX_PER_RUN` (`50`), `MAIL_WATCH_BACKFILL_HOURS` (`24`), `MAIL_WATCH_AUTONOMOUS` (`false`) |
| the mail | `MAIL_ROUTES`, `MAIL_KNOWN_DOMAINS`, `MAIL_BODY_MAX_CHARS` (`20000`), `MAIL_RETENTION_DAYS` (`30`), `MAIL_SPIKE_THRESHOLD` (`10`) |
| the source | `MAIL_SOURCE` (`gmail`), the `GMAIL_*` credentials, in the job's environment only |
| links | `PUBLIC_WEB_URL`, `LANGFUSE_PUBLIC_URL` |

## 6. Metrics and alerts

`agent_mail_items_total`, `agent_mail_watch_runs_total`, `agent_playbook_gate_total{playbook}`, `agent_claimed_unrun_total`, `agent_skill_found_by_name_total{indexed}`; alerts `MailHeldBackAsHostile`, `MailWatchFailing`,
`MailWeeklyReviewNotStarted`.
