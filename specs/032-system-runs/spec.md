# Feature Specification: system runs, a deployment's own pipeline starts an agent turn the team answers

**Feature Branch**: `feat/system-runs`

**Created**: 2026-12-06

**Status**: Built, **awaiting the maintainer's sign-off**: it amends constitution Principle II again (4.0.0 to **5.0.0**, MAJOR), because it lifts for one defined case the rule that a cron or other unattended job never enters the agent loop and that an unattended caller auto-declines; merging the pull request is that sign-off, as for [specs/028](../028-autonomous-mode/spec.md) and [specs/031](../031-shared-sessions/spec.md). Stacked on specs/031 (PR #359). It is part 2 of 3: **specs/033 (not yet written) is the team mailbox** that uses it. The service account's token path was **measured on a real Casdoor** (2026-12-07): the runner is an ordinary user of the tenant, not a client-credentials application (see "The service account" and "Not verified").

**Input**: "should the watcher just send some kind of queued trigger that starts a turn as a system owner? (while who is able to read and approve is already in the claim roles like admin, manager ...)", "I think that could be multiple on demand sessions (digest could go to its relevant sessions like kind of system or watcher msg, then the agentic graph run will decide whether that needs an approval mid run to designated approvers or relevant permitted roles)", "could that be dynamic, like only not-auto when an email is triaged as some kind of potential attack, otherwise auto, as the internal retrieval of uploaded documents can have malicious instructions anyway?", and "is there any good mechanism that lets this mailbox sessions/domain agent/or feature be kind of shared supporting across multiple domains more autonomously rather than just another isolated domain?". Then, on the isolated domain: "No inbox domain; route into support/ops/sales".

The sources and what each does and does not say are in [research.md](research.md) here and in [specs/031 research.md](../031-shared-sessions/research.md).

## Why

[specs/031](../031-shared-sessions/spec.md) lets a team open a conversation by role and lets its approvers answer. It does not let anything **start** one. A mail watcher, a monitoring poll or a nightly job that notices something has nobody to ask, and the constitution says two things about it: a scheduled job never enters the tool-calling agent loop, and a caller with nobody to approve auto-declines a pause. Both are right for what they were written for (a Telegram chat that cannot show a card; a cron that would otherwise write unreviewed). Both also mean the team's own pipeline can post a summary and cannot have the agent work an item, which is the feature the team wants.

A **system run** is the narrow exception. The pipeline is a **client of the API**, like any other, and the turn it starts is an ordinary attended turn whose pauses a team approver answers. Everything that makes that safe is in what the pipeline is **not** allowed to carry: no text of its own source, no choice of conversation, no approval.

## The mechanism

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

## Answers to the questions

**"Should the watcher just send a queued trigger that starts a turn as a system owner?"** Yes in effect, with two changes. The watcher calls the API as a service account instead of publishing to Redis itself, so there is still one producer and one place that checks. And the "system owner" has **no standing beyond starting**: it owns the conversation (so the store has an owner) and is barred from answering it.

**"Multiple on-demand sessions, and the graph decides whether it needs an approval?"** One conversation per event that needed the agent, created only when the watcher's own checks decide it does, so a quiet mailbox creates none. The decision whether a step needs an approval is **not the model's**: it is the tool's declared tier (`read_only` / `mutating` / `outward`), enforced in code at the gate. The model chooses which tool to call; the gate decides whether a person must answer, and a tool that declares no tier is treated as `outward`, the strictest (`tool_capability`: it asks). That is what lets "the graph decides mid-run" be safe: a run that reaches a write pauses for the approvers, and one that only reads finishes.

**"Dynamic: only not-auto when an email is triaged as a potential attack?"** Yes, but only in one direction. The watcher's classifier can **lower** autonomy for an event (label it `suspected_attack` and do not ask for it) and cannot raise it: autonomy needs the operator to have named the domain and the tools first. The reasoning in the question is right that a document in the knowledge base can hold hostile text too, which is why an event can never raise the ceiling: the ceiling is the operator's, set per tool, and `outward` calls (a send, a post, a web search) are never approved automatically at all.

**"Shared across domains, not another isolated domain?"** There is **no inbox domain**. The watcher routes each event to the domain that owns the work (support, ops, sales) by choosing the `X-Domain` of its `POST /v1/system-runs`, and that domain's own skills and tools run it. The same mechanism serves all of them: the operator names the domains runs may start in, and a role is named per domain (`support=mail-lead,ops=oncall`) so each team answers for its own. Specs/033 builds the routing; this builds what it routes through.

## User stories

### User Story 1 - An operator allows a pipeline to start runs (P1)
1. **Given** no settings, **Then** nothing changes: `POST /v1/system-runs` is a 403 for everyone and every other route behaves as before.
2. **Given** `SYSTEM_RUN_ROLES` and `SYSTEM_RUN_DOMAINS`, **Then** a service account whose token carries the role may start runs in those domains and nowhere else.
3. **Given** the service account also holds an approver role in the domain, **Then** its start is refused.
4. **Given** a registered platform's user or header mode, **Then** it is refused whatever it sends.

### User Story 2 - An event becomes one run, once (P1)
1. **Given** a playbook that is a skill of the domain, a reference and labels, **Then** one turn is queued with the server-built message and the run's thread is flagged as the team's.
2. **Given** the same event again, **Then** the answer is `started: false` and nothing is queued, whether it arrives a second later or a day later, and two at the same moment start one.
3. **Given** a playbook that is not a skill of that domain, a reference with a space or a quote, a label outside the list, or any extra field, **Then** it is a 422 and nothing is claimed.
4. **Given** the queue refuses the publish, **Then** the conversation and the claim are given back, so sending the event again starts it.

### User Story 3 - The team answers what the run pauses on (P1)
1. **Given** a run reaches a write, **Then** it pauses, the tenant's team channel gets a notice with the title and domain, and the domain's approvers see it in their approvals list.
2. **Given** an approver answers, **Then** it resumes as in 031 (`approval_answered`, `basis=approver`).
3. **Given** the runner tries to answer, **Then** it is refused (`runner_cannot_answer`), even though it owns the conversation.
4. **Given** nobody answers within the window, **Then** `make expire-system-runs` cancels the pause (the write never runs), tells the team channel, and counts it.
5. **Given** a person of the same domain with no role, **Then** the run does not exist for them, and their own conversations are untouched.

### User Story 4 - The pipeline is bounded (P2)
1. **Given** the hourly or open-run cap is reached, **Then** a new event is a 429 and an event already started is still answered `started: false`.
2. **Given** a cap was hit for 30 minutes, **Then** the `SystemRunsCapped` alert fires: the team is behind on approvals.

## Edge cases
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

## Requirements

- **FR-001** Nothing starts unless the operator named both a role and a domain; unset, half-set and unknown mean refused.
- **FR-002** The first message is built by the server from a playbook that exists in the domain, a reference matching the pattern and labels from the closed list, and carries nothing the event's source wrote. A request body with any other field is refused.
- **FR-003** A run is attended: a write pauses; no code path of a system run declines or approves by itself except autonomous mode as 028 defines it.
- **FR-004** The runner never answers an approval, whether or not it owns the conversation, and a runner that holds an approver role is refused at the start.
- **FR-005** One run per (tenant, domain, playbook, reference), exactly once across redelivery and concurrency, with a compensation when the publish fails.
- **FR-006** Per-tenant caps on runs started per hour and runs in progress or paused; a pause unanswered for the window is cancelled, never approved.
- **FR-007** A conversation is open to a role only if created as the team's AND in a domain runs start in; a person's own conversations in that domain stay private.
- **FR-008** Autonomy for a run needs the operator's domain and the event's ask; nothing an event carries raises it.
- **FR-009** Every start is logged (`system_run_started`: tenant, service account, domain, playbook, reference, thread) and counted (`agent_system_run_total{outcome}`).
- **FR-010** With no setting, behaviour and responses are unchanged (the API contract grows by one route).

## Constitution check

- **II, approval (non-negotiable, amended to 5.0.0):** the amendment is the seven conditions now in Principle II, each held by a test: the roles and domains and the refused callers (`tests/core/test_system_runs_rules.py`, `tests/agent/runtime/test_system_runs.py`), the closed form (`tests/core/test_system_runs_rules.py`, `tests/adapters/inbound/api/test_system_run_route.py`), the pause answered only by an approver and never the runner (`test_the_runner_never_answers_a_pause_not_even_in_the_conversation_it_owns`), the caps and the expiry (`tests/agent/runtime/test_system_run_expiry.py`), the notice, autonomy only lowered, and the log and count. **It widens what may start an agent turn without a person, so it is a MAJOR amendment, and merging this PR is the maintainer's sign-off.** The one judgment call to read: the expiry sweep is an operator's job that calls `cancel_run` in its own process. That takes the gate's abort edge (no model call, no tool) and is exactly what `POST /chat/cancel` does in a worker; I read it as not entering the agent loop, and the maintainer may read the cron bullet differently.
- **I, tenant isolation:** the caps, the expiry's notice, the lookups and the thread are scoped to the tenant; the expiry sweep spans tenants **on purpose**, like `list_inactive`, and a test holds that no driving adapter names it.
- **III, typed tools:** unchanged. No tool is added; the playbook is a skill that already exists.
- **IV, exactly-once:** the start is idempotent by derivation and by the queue's own atomic claim; a resume is still the same `/chat/resume` with `approval_id`.
- **V, observable failure:** `agent_system_run_total`, `system_run_started` / `_refused` / `_duplicate` / `_expired` log lines, the `SystemRunsCapped` alert.
- **VI, untrusted content:** the whole design: the message carries no source text, the reference cannot hold a sentence, the labels are words from a list, the title shown to people is built from the two checked tokens.
- **VII, tests:** the rule, the runtime, the route, the sweep and the job are hermetic; the SQL ran against a real Postgres.
- **VIII, honest gaps:** below.

## What was built

- **`app/core/system_runs.py`** (pure): the closed vocabulary, the checks, the derived thread id, the server-built message, `StartRules` (who may start, `is_runner`, autonomy only lowered). **`app/core/session_access.py`:** `flagged_domains`, `may_share`, `opens`, `decide(..., conversation_shared)`, `split_names`.
- **`app/agent/runtime/system_runs.py`:** `start` and `announce_pause`. **`system_run_expiry.py`:** the sweep. **`sessions.py`:** `authorize` (flag, runner bar), the listings for flagged domains, `claim_session(shared=)`. **`approval_hints.py`:** a team run's pause goes to the team channel. **`core.py`:** the author stamp for role holders only in a flagged-only domain.
- **`POST /v1/system-runs`** (`routers/system_runs.py`, schema, OpenAPI **4.13.0**, authlimit route class `turn`, Bruno), and `make expire-system-runs` (`scripts/jobs/expire_system_runs.py`).
- **Ports and Postgres:** `SessionRef` (`find`), `claim(shared=)`, `list_shared(flagged_only=)`, `list_waiting_shared(flagged_domains=)`, `count_team_runs`, `list_expired_waiting`; `postgres-init/31-chat-sessions-shared-flag.sql` (a column and a partial index), listed in `appdata-migrate.sh`.
- **Settings:** `SYSTEM_RUN_ROLES`, `SYSTEM_RUN_DOMAINS`, `SYSTEM_RUN_AUTONOMOUS_DOMAINS`, `SYSTEM_RUN_MAX_PER_HOUR`, `SYSTEM_RUN_MAX_OPEN`, `SYSTEM_RUN_PAUSE_EXPIRY_HOURS` (`.env.example`, `prod.env.example`, both `app.yml`). Metric `agent_system_run_total`, alert `SystemRunsCapped`.
- **Docs:** docs/ACCESS_PATTERNS.md 143 to 145; constitution 5.0.0.

## The service account (measured on a real Casdoor, 2026-12-07)

This spec first assumed the runner would be a Casdoor **client-credentials** application. Measured against the pinned Casdoor and an authlimit built from the branch, with throwaway objects in the `ecorp` organization:

| How the runner gets a token | Result |
|---|---|
| **Client credentials** (an application of the organization with that grant) | A token with `owner` = `admin` (the application's owner, not the tenant), `sub` = `admin/<application>`, **no roles**, and the client id as `aud`. authlimit refuses it: **401**. Not viable. |
| **Password grant** (a user of the tenant, the application with the `password` grant) | A token with `owner` = `ecorp` and the roles, but `aud` is the **client id**, because Casdoor ignores `resource` on this grant. authlimit refuses it: **401**. Not viable without loosening the audience check, which this does not do. |
| **Authorization code once, then the refresh grant** (a user of the tenant) | `owner` = `ecorp`, `sub` the user's id, scope `api:chat`, `aud` the API, `roles` present; the refresh grant returns the same. authlimit signs `roles=['<role>']` into the identity and **accepts `POST /v1/system-runs`** (the route class `turn`). **This is the way.** |

So the runner is an **ordinary Casdoor user** of the tenant's organization (no password a person knows), a member of a role listed in `SYSTEM_RUN_ROLES`, signed in once through the same authorization-code flow as a person, whose **refresh token** the watcher keeps and uses to get access tokens. Two facts followed for specs/033, **superseded there**: the first design kept the refresh token (a secret to store, replace when the reply names a new one, and re-issue after `refreshExpireInHours`). The watcher instead signs in headlessly at the start of each run with the account's password (`oauth.password_sign_in`, the way Telegram's development people do), so nothing is stored or rotated; the account has a password the operator holds in `MAIL_WATCH_PASSWORD`, and a refused sign-in is never retried. The roles reach the API only because the chat API's applications are `JWT-Custom` with `Roles` (specs/031, ACCESS_PATTERNS.md 140): the same bootstrap change is what makes this account's role visible. Not tried: the web sign-in of that user through a browser (it never needs one but the first time), and what a role granted through a group or a permission looks like in the token.

## Not verified

- **A system run was never started through the real door with the real route.** The token path above was measured up to authlimit's `/v1/check` for `POST /v1/system-runs` (200); the API process on this branch was not behind the door in that run.
- **End to end (added after the first draft):** `tests/integration/test_system_run_real_stack.py` runs a system run in real processes: real Postgres and Redis, the API in identity mode, an agent worker, the real graph and tool, and `loadtest/fake_llm_server.py` as the model (it decides on `create_ticket`, a `mutating` tool). Seven tests, all passing locally: the write pauses and is listed to an approver; a reader reads and cannot answer, and the runner cannot answer its own run (a mutation of that rule makes the test fail with a 200); a person with no role finds nothing; a redelivered event starts nothing; the approval writes the ticket once, **as the approver** (a resumed tool runs under whoever answered, so that is the name on the row); an unanswered pause is cancelled by the sweep with no write. **What it does not prove:** a real model choosing the write (the model is scripted), the real door (the test signs identities itself: the door's side was measured separately), the web client, and the team-channel notice on a real Slack.
- **The `cancel_run` call from the sweep's own process** now runs against a real checkpointer in `tests/integration/test_system_run_real_stack.py` (the pause is gone and nothing is written).
- **The web client** was not changed and not driven: a team run appears in the existing "Team" list for a role holder, and its pause in the approvals list, through the 031 code.
- **The caps are soft** and the window is from the last message (both above); no load was applied.
- **A system run's cost** is charged to the service account's tenant like any turn; a budget refusal ends the run with the usual error event and is not retried.
