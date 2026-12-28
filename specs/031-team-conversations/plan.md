# Implementation Plan: Team Conversations, System Runs and Turn Hints

**Spec**: [spec.md](spec.md) · **Research**: [research.md](research.md) · **Data model**: [data-model.md](data-model.md) · **Contracts**: [contracts/](contracts/) · **Tasks**: [tasks.md](tasks.md)

**Status**: assembled 2026-12-27. The sections named "What was built", "Constitution check" and the ones about the stream are the original texts of the three specs; the summary, the structure and the complexity table are new.

## Summary

One pure default-deny function, `session_access.decide`, answers who may read, send, answer, stop or delete. System runs add a flag that a conversation gets once, when a pipeline's closed request creates it. Turn hints split
the same function in two halves, "publish to" and "listen on", so a signal reaches exactly the people the function would let read.

## Project Structure

```text
app/core/session_access.py          # decide: who may do what to a conversation (031)
app/core/system_runs.py             # the closed form, the derived thread id, who may start one (032)
app/core/hint_audience.py           # the same rule as two halves that meet in a channel name (035)
app/agent/runtime/sessions.py       # authorize, the lists
app/agent/runtime/system_runs.py, system_run_expiry.py, hints.py
app/ports/outbound/{sessions,hints}.py
app/adapters/outbound/postgres/     # the sessions store
app/adapters/outbound/redis/hints.py
app/adapters/inbound/api/routers/{chat,system_runs,hints}.py
scripts/jobs/expire_system_runs.py
postgres-init/30-chat-sessions-shared-index.sql, 31-chat-sessions-shared-flag.sql
services/authlimit/internal/roles/  # the role claim, cleaned
web/src/shared/api/hints.ts, web/src/app/{hints,refresh}.ts
```

## Part 1: shared conversations (031)

### What was built

- **`services/authlimit`:** `internal/roles` (the cleaning rule), `extjwt` (reads `AUTHLIMIT_ROLES_CLAIM`), `identity` (mints `roles` only when there are some, so the golden identity does not change), `server`. Contract: [specs/018 contracts/authlimit.md](../018-authlimit-edge-auth/contracts/authlimit.md).
- **`app/core/session_access.py`:** `Action`, `AccessRules`, `Decision`, `decide` (pure; a test holds its imports to the language and the settings type). **`app/core/security.py`:** `clean_role_names`, `roles_of`, `author_label`. **`app/platform/internal_identity.py`** and **`app/adapters/inbound/api/deps.py`:** the verified roles into `ctx.claims["roles"]`.
- **`app/ports/outbound/sessions.py`** and the Postgres adapter: `find`, `list_shared`, `list_waiting_shared`, and `set_approval_waiting` without a principal for a shared domain. `postgres-init/30-chat-sessions-shared-index.sql`, listed in `appdata-migrate.sh`.
- **`app/agent/runtime/sessions.py`:** `authorize`, `shared_sessions`, `waiting_shared_sessions`. **`inbox.py`**, **`core.py`**, **`stream.py`:** the pending list, the author and the message's `author`.
- **`app/adapters/inbound/api/routers/chat.py`:** every route that touches a conversation asks `authorize` with the action it means; feedback and delete stay owner-only.
- **Settings** (`app/core/config.py`, `.env.example`, `prod.env.example`, both `app.yml`): `SHARED_SESSION_DOMAINS`, `SHARED_SESSION_READER_ROLES`, `SHARED_SESSION_APPROVER_ROLES`, `SHARED_SESSION_READERS_CAN_CONTINUE`, and authlimit's `AUTHLIMIT_ROLES_CLAIM`.
- **OpenAPI 4.12.0, Bruno, and the web client:** the shared lists, a "Team" tag, the read-only composer and the author on each message.
- **Docs:** docs/ACCESS_PATTERNS.md 140 to 142; constitution 4.0.0.

### Constitution check

- **I, tenant isolation:** unchanged for tenants. The lookup is scoped to the caller's own tenant, so another company's approver reaches no thread of this one; `decide` refuses a tenant mismatch a second time. The one exception to "for personal data, owner" is the shared domain, which Principle II now names.
- **II, approval (non-negotiable, amended to 4.0.0):** the answer to a pause may now come from an approver of a shared conversation, **as a person**: the role is the token's, the decision is one pure function, a reader never answers, the answer is logged with its basis, and the bots stay owner-only. A platform's user and an unattended caller never hold a role. **This widens who may answer, so it is a MAJOR amendment under the constitution's own rule, and merging this PR is the maintainer's sign-off.** Autonomous mode is untouched: a teammate's answer is no autonomous approval.
- **III, typed tools:** unchanged. No tool is added.
- **IV, exactly-once:** unchanged. A teammate's resume is the same `/chat/resume` with the same `approval_id` guard; two approvers answering at once is the existing superseded-approval path, not a new one.
- **V, observable failure:** `agent_session_access_total`, the `session_access` log line, and `approval_answered` with `basis`.
- **VI, untrusted content:** an author label is a display name a person typed into their profile, so it is cleaned again here (`clean_display_name`: whitespace made one space, control and invisible format characters such as a right-to-left override dropped, length cut) and shown as text; a message's author is never read as an instruction.
- **VII, tests:** the whole matrix, the routes and the SQL are hermetic tests; the Postgres behaviour needs CI (below).
- **VIII, honest gaps:** below.

## Part 2: system runs (032)

### What was built

- **`app/core/system_runs.py`** (pure): the closed vocabulary, the checks, the derived thread id, the server-built message, `StartRules` (who may start, `is_runner`, autonomy only lowered). **`app/core/session_access.py`:** `flagged_domains`, `may_share`, `opens`, `decide(..., conversation_shared)`, `split_names`.
- **`app/agent/runtime/system_runs.py`:** `start` and `announce_pause`. **`system_run_expiry.py`:** the sweep. **`sessions.py`:** `authorize` (flag, runner bar), the listings for flagged domains, `claim_session(shared=)`. **`approval_hints.py`:** a team run's pause goes to the team channel. **`core.py`:** the author stamp for role holders only in a flagged-only domain.
- **`POST /v1/system-runs`** (`routers/system_runs.py`, schema, OpenAPI **4.13.0**, authlimit route class `turn`, Bruno), and `make expire-system-runs` (`scripts/jobs/expire_system_runs.py`).
- **Ports and Postgres:** `SessionRef` (`find`), `claim(shared=)`, `list_shared(flagged_only=)`, `list_waiting_shared(flagged_domains=)`, `count_team_runs`, `list_expired_waiting`; `postgres-init/31-chat-sessions-shared-flag.sql` (a column and a partial index), listed in `appdata-migrate.sh`.
- **Settings:** `SYSTEM_RUN_ROLES`, `SYSTEM_RUN_DOMAINS`, `SYSTEM_RUN_AUTONOMOUS_DOMAINS`, `SYSTEM_RUN_MAX_PER_HOUR`, `SYSTEM_RUN_MAX_OPEN`, `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` (`.env.example`, `prod.env.example`, both `app.yml`). Metric `agent_system_run_total`, alert `SystemRunsCapped`.
- **Docs:** docs/ACCESS_PATTERNS.md 143 to 145; constitution 5.0.0.

### Constitution check

- **II, approval (non-negotiable, amended to 5.0.0):** the amendment is the seven conditions now in Principle II, each held by a test: the roles and domains and the refused callers (`tests/core/test_system_runs_rules.py`, `tests/agent/runtime/test_system_runs.py`), the closed form (`tests/core/test_system_runs_rules.py`, `tests/adapters/inbound/api/test_system_run_route.py`), the pause answered only by an approver and never the runner (`test_the_runner_never_answers_a_pause_not_even_in_the_conversation_it_owns`), the caps and the expiry (`tests/agent/runtime/test_system_run_expiry.py`), the notice, autonomy only lowered, and the log and count. **It widens what may start an agent turn without a person, so it is a MAJOR amendment, and merging this PR is the maintainer's sign-off.** The one judgment call to read: the expiry sweep is an operator's job that calls `cancel_run` in its own process. That takes the gate's abort edge (no model call, no tool) and is exactly what `POST /chat/cancel` does in a worker; I read it as not entering the agent loop, and the maintainer may read the cron bullet differently.
- **I, tenant isolation:** the caps, the expiry's notice, the lookups and the thread are scoped to the tenant; the expiry sweep spans tenants **on purpose**, like `list_inactive`, and a test holds that no driving adapter names it.
- **III, typed tools:** unchanged. No tool is added; the playbook is a skill that already exists.
- **IV, exactly-once:** the start is idempotent by derivation and by the queue's own atomic claim; a resume is still the same `/chat/resume` with `approval_id`.
- **V, observable failure:** `agent_system_run_total`, `system_run_started` / `_refused` / `_duplicate` / `_expired` log lines, the `SystemRunsCapped` alert.
- **VI, untrusted content:** the whole design: the message carries no source text, the reference cannot hold a sentence, the labels are words from a list, the title shown to people is built from the two checked tokens.
- **VII, tests:** the rule, the runtime, the route, the sweep and the job are hermetic; the SQL ran against a real Postgres.
- **VIII, honest gaps:** below.

### The service account (measured on a real Casdoor, 2026-12-07)

This spec first assumed the runner would be a Casdoor **client-credentials** application. Measured against the pinned Casdoor and an authlimit built from the branch, with throwaway objects in the `ecorp` organization:

| How the runner gets a token | Result |
|---|---|
| **Client credentials** (an application of the organization with that grant) | A token with `owner` = `admin` (the application's owner, not the tenant), `sub` = `admin/<application>`, **no roles**, and the client id as `aud`. authlimit refuses it: **401**. Not viable. |
| **Password grant** (a user of the tenant, the application with the `password` grant) | A token with `owner` = `ecorp` and the roles, but `aud` is the **client id**, because Casdoor ignores `resource` on this grant. authlimit refuses it: **401**. Not viable without loosening the audience check, which this does not do. |
| **Authorization code once, then the refresh grant** (a user of the tenant) | `owner` = `ecorp`, `sub` the user's id, scope `api:chat`, `aud` the API, `roles` present; the refresh grant returns the same. authlimit signs `roles=['<role>']` into the identity and **accepts `POST /v1/system-runs`** (the route class `turn`). **This is the way.** |

So the runner is an **ordinary Casdoor user** of the tenant's organization (no password a person knows), a member of a role listed in `SYSTEM_RUN_ROLES`, signed in once through the same authorization-code flow as a person, whose **refresh token** the watcher keeps and uses to get access tokens. Two facts followed for specs/033, **superseded there**: the first design kept the refresh token (a secret to store, replace when the reply names a new one, and re-issue after `refreshExpireInHours`). The watcher instead signs in headlessly at the start of each run with the account's password (`oauth.password_sign_in`, the way Telegram's development people do), so nothing is stored or rotated; the account has a password the operator holds in `MAIL_WATCH_PASSWORD`, and a refused sign-in is never retried. The roles reach the API only because the chat API's applications are `JWT-Custom` with `Roles` (specs/031, ACCESS_PATTERNS.md 140): the same bootstrap change is what makes this account's role visible. Not tried: the web sign-in of that user through a browser (it never needs one but the first time), and what a role granted through a group or a permission looks like in the token.

## Part 3: turn hints (035)

### Where it is published

The worker (`app/adapters/inbound/workers/agent_worker.py`), through `app/agent/runtime/hints.py`:
- `started` right after it has published its "started" event, which is what `/live` reads. Told earlier, a page would ask, hear "nothing yet" and wait for its poll. Every job kind that takes a job goes through `_take_job`.
- `settled` after the terminal event and the lock's release, error event included, and not for a job that was withdrawn or found its conversation busy.
- Never raises, bounded to 2 s, counted (`agent_hint_published_total{kind,outcome}`): a notification beside a turn must not be able to fail it.

### The bus

`HintBus` (`app/ports/outbound/hints.py`), adapter `app/adapters/outbound/redis/hints.py`.

- **Pub/Sub, not a stream.** A hint is a signal the page can recompute, so nothing is stored: no `MAXLEN` to tune, nothing on the queue's `noeviction` Redis, no cursor to keep, and no `Last-Event-ID` (a reconnect refetches, which it must do anyway). A stream would add replay for a signal that does not need it.
- **One connection per API process.** A subscribed Redis connection can do nothing else, so one per page would be one per tab. A reader task owns it and hands each message to the bounded queue of each page listening; a channel is subscribed with its first listener and dropped with its last; with none the connection is closed. A thousand pages are a thousand queues.
- **A slow page costs a bounded queue, not memory.** A full queue is replaced by one `resync`. A dropped connection to Redis sends every reader one `resync` (redis-py subscribes again by itself; what was published in between is gone).
- **At most once, and once.** A hint a person receives on two channels (the owner of a team conversation who also approves) is delivered once: every publish carries an id.

### What bounds a stream

| Bound | Why |
|---|---|
| `HINTS_MAX_AGE_SECONDS` (600): the server ends it with `bye` | the front door verified roles once, at connect; this is when they are read again and the longest a revoked person keeps hearing hints. It also spreads reconnects after a deploy. |
| `HINTS_MAX_PER_PERSON` (5), a 429 | the front door bounds how often a person may connect; this bounds how many they may hold. Per API process. |
| a stop signal ends every stream with `bye` (`drain.py`) | uvicorn waits for every open connection before it runs the lifespan shutdown (read in 0.52.4: no timeout unless `timeout_graceful_shutdown`), so each deploy would wait out the 60 s grace period and be killed. |
| `HINTS_QUEUE_SIZE` (64) per reader | see the bus |
| `HINTS_KEEPALIVE_SECONDS` (20) | below the shortest idle timeout in front of the API |

What a stream acquires (its place in the per-person count, its subscription) is released by the response's own `__call__`, so a disconnect at any point, before a byte is sent included, returns it. Opened and closed streams are counted by reason (`agent_hint_streams_*`).

### Part 2: the web client (PR B)

`web/src/shared/api/hints.ts` is the reader (no React; the link's state is a small store the features read), `web/src/app/hints.ts` is the one place that maps a hint to what the page refetches, and `web/src/app/refresh.ts` is the list a settled turn refreshes, shared with `app/wiring.ts` so a turn of this page's own and one heard from the server cannot drift apart.

- **At `hello`** it refetches everything it shows (the gap before the stream was listening is unknown). **`started`**: `GET /chat/sessions/{id}/live` for the conversation that is open (the store then follows the turn, as in 165) and the conversation list (a run a pipeline started is new there). **`settled`**: what a turn of its own would refresh. **`resync`**: all of it, `live` included.
- **Connecting again.** After `bye age`, a spread of up to 2 s. After a failure a wait that doubles from 2 s to a cap of 30 s, half fixed and half random (never at once, and a deploy's herd is spread); a `Retry-After` is honoured. A stream that never said hello, said `unavailable` or died within 20 s counts as a failure; one that lived longer starts over. A 404 (hints off, or an API older than hints) and a 401 stop it for good: the page polls as it did. A different person is a different stream, because the server reads who they are only at connect.
- **What slows.** Only the `live` poll, to five minutes while the stream is up (and back to the backoff of 165 the moment it is not): it is the one poll a `started` hint replaces completely. The conversation list, the approvals and the notices keep their 60 s. The first draft of this spec slowed all of them; that would have left a deleted conversation, a notice written outside a turn and an expired pause stale for five minutes, because none of those is a hint.
- **Found while building it:** the stop button and the expiry sweep end a paused run through `stream.cancel_run`, with no worker job, so no `settled` was ever published for them: every other page's approvals list kept the pause until its poll. `cancel_run` now announces `settled` (regression test: it fails without the line). The contract also did not say that `bye` can carry `unavailable`, which the route has sent since 4.18.0; documented in 4.18.1.

### Constitution check

- **I, tenant isolation (non-negotiable):** the audience rule is `decide(READ)` split in two and proved equal over the matrix above; channels are per tenant and never tenant-wide; the stream shows ids only and the page's every follow-up goes through `sessions.authorize`, so a defect here is a wrong signal and not a disclosure. A person in another tenant never hears it whatever their roles (tested through the real route).
- **II, approval (non-negotiable):** untouched. No tool, no approval path, no write; a hint decides and shows nothing, and a page that hears `settled` for a pause learns of it by the same `GET /chat/approvals` as before.
- **IV, exactly-once:** no side effect. A repeated, lost or late hint changes nothing but when a page looks.
- **V, bounded, observable failure:** every bound above; every degrade (a failed publish, a resync, a refused stream) is counted; a broken bus ends a stream with `bye unavailable`, never a 500 inside an open one, and never fails a turn.
- **VI, untrusted content is data:** a message on a channel is decoded as a closed shape and anything else is dropped; `resync` is made by the reader and a publisher cannot force one.
- **VII, tests:** the pure rule exhaustively; the publisher, the worker (the order against the results stream, a failing bus, a withdrawn job); the bus against a fake, and again against a real Redis including the dropped connection; the route's frames, who hears what end to end, every bound and every leak.
- **VIII, honest gaps:** below.

### Rollout

`HINTS_ENABLED=false` by default: the route is a 404 and nothing is looked up or published. Turn it on in dev (`HINTS_ENABLED=true` in `.env`, then recreate the API and the workers with `up -d`: `restart` does not read the environment again, and a container does not read `.env` at all, only what `deploy/dev/app.yml` passes) and watch `agent_hint_published_total` (a rising `failed` or `no_session`), `agent_hint_resync_total`, and opened minus closed streams per replica. Production follows once a deploy has been watched to drain.

## Complexity Tracking

| Deviation | Why | Simpler alternative rejected because |
|---|---|---|
| A person other than the owner may answer a pause (4.0.0) | a team's work must not wait for one person | one shared account hides who approved |
| A pipeline may start an agent turn (5.0.0) | a watcher can post a summary but could not have the agent work an item | publishing to the queue directly makes a second producer with no check |
| A second way to learn of a turn, beside the poll | the poll costs a request for each page and answers late | the poll alone; it stays as the safety net |
