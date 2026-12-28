# Data Model: Team Conversations, System Runs and Turn Hints

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Research**: [research.md](./research.md)

**Status**: Retrospective, written 2026-12-27 from the code and the schema scripts.

## 1. The conversation (`chat_sessions`)

| Column | Added by | Meaning |
|---|---|---|
| `approval_waiting` | `postgres-init/27-*` | a pause waits; a teammate's turn marks the owner's row |
| `shared` | `postgres-init/31-chat-sessions-shared-flag.sql` | created as the team's by a system run; written once, by the insert |
| `labels` | `postgres-init/35-*` | the labels its event carried (specs/034) |
| `stopped` | `postgres-init/37-*` | a stopped run (specs/034) |

Indexes: `chat_sessions_tenant_domain_idx` (script 30), a partial one for the flag (script 31).

## 2. The access rule (`app/core/session_access.py`)

| Type | Fields or values |
|---|---|
| `Action` | read, send, resume, cancel, delete |
| `AccessRules` | the shared domains, the reader and approver roles (for all domains or for one), the reader switch, the flagged domains |
| `Decision` | allowed or not, with a basis: owner, approver, reader or none |

A conversation opens to a role when its domain is shared, or when it was created as the team's **and** its domain is one runs start in.

## 3. A system run (`app/core/system_runs.py`)

| Field | Rule |
|---|---|
| `playbook` | `^[a-z0-9][a-z0-9-]{1,63}$`, and a skill of the domain |
| `ref` | `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` |
| `labels` | from `urgent`, `needs_reply`, `suspected_attack`, `has_attachment`, `unknown_sender`, `routine` |
| `autonomous` | only an ask; the operator's list decides |
| thread id | `sysrun:` and a digest of tenant, domain, playbook and reference |

**States**: started; running; waiting; answered (running again) or cancelled after the window; finished.

Refusals at the start: `off`, `no_role`, `domain`, `runner_is_approver`, `platform`.

## 4. A hint (`app/ports/outbound/hints.py`, `app/core/hint_audience.py`)

| Part | Value |
|---|---|
| kind | `started`, `settled`; `resync` is made by the reader and never published |
| ids | the thread and the domain, and one id for each publish so it is delivered once |
| channel | `agent:hints:` and a digest of person or domain, tenant and id |

Nothing is stored.

## 5. Settings

| Part | Settings |
|---|---|
| 031 | `SHARED_SESSION_DOMAINS`, `SHARED_SESSION_READER_ROLES`, `SHARED_SESSION_APPROVER_ROLES` (empty), `SHARED_SESSION_READERS_CAN_CONTINUE` (`false`), `AUTHLIMIT_ROLES_CLAIM` (`roles`) |
| 032 | `SYSTEM_RUN_ROLES`, `SYSTEM_RUN_DOMAINS`, `SYSTEM_RUN_AUTONOMOUS_DOMAINS` (empty), `SYSTEM_RUN_MAX_PER_HOUR` (`30`), `SYSTEM_RUN_MAX_OPEN` (`20`), `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` (`24`) |
| 035 | `HINTS_ENABLED` (`false`), `HINTS_MAX_PER_PERSON` (`5`), `HINTS_MAX_AGE_SECONDS` (`600`), `HINTS_KEEPALIVE_SECONDS` (`20`), `HINTS_QUEUE_SIZE` (`64`) |

## 6. Metrics and log lines

`agent_session_access_total{action,basis,outcome}`, `approval_answered` with `basis`; `agent_system_run_total{outcome}`, `system_run_started`, alert `SystemRunsCapped`; `agent_hint_published_total{kind,outcome}`,
`agent_hint_resync_total`, and the opened and closed streams by reason.
