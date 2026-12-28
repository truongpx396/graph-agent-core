# Quickstart: Validate Team Conversations, System Runs and Turn Hints

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

**Status**: Retrospective, written 2026-12-27; "Not verified" is the original text of the three specs. **Activate the venv**: `source .venv/bin/activate`.

## Tier 1: hermetic

```bash
pytest -q tests/core/test_session_access.py tests/core/test_system_runs_rules.py tests/core/test_hint_audience.py \
  tests/core/test_hint_settings_reach_containers.py tests/agent/runtime/test_shared_sessions.py \
  tests/agent/runtime/test_system_runs.py tests/agent/runtime/test_system_run_expiry.py tests/agent/runtime/test_hints.py \
  tests/agent/runtime/test_approval_mark.py tests/adapters/inbound/api/test_shared_session_routes.py \
  tests/adapters/inbound/api/test_system_run_route.py tests/adapters/inbound/api/test_chat_events.py \
  tests/adapters/inbound/workers/test_turn_hints_from_worker.py tests/adapters/outbound/redis/test_hints_bus.py \
  tests/scripts/jobs/test_expire_system_runs.py
make web-check                 # the web client's side (needs Node)
```

**Expected** (observed 2026-12-27): `376 passed` for the Python set.

| Requirement | Evidence |
|---|---|
| FR-001, FR-003, FR-005, FR-007, SC-001 | `tests/core/test_session_access.py` |
| FR-002 | `tests/adapters/inbound/api/`, `services/authlimit/internal/roles/` |
| FR-004, FR-006 | `tests/adapters/inbound/api/test_shared_session_routes.py` |
| 032-FR-001, 032-FR-002, 032-FR-008 | `tests/core/test_system_runs_rules.py` |
| 032-FR-003 to 032-FR-005, 032-FR-009 | `tests/agent/runtime/test_system_runs.py` |
| 032-FR-006 | `tests/agent/runtime/test_system_run_expiry.py`, `test_system_runs.py` |
| 032-FR-007 | `tests/core/test_session_access.py`, `test_shared_sessions.py` |
| 035-FR-001, 035-FR-002 | `tests/core/test_hint_audience.py`, `test_chat_events.py` |
| 035-FR-003, 035-FR-004 | `test_turn_hints_from_worker.py`, `test_hints.py` |
| 035-FR-005, 035-FR-007 | `test_chat_events.py`, `test_hints_bus.py` |
| 035-FR-006 | the web client's tests of `web/src/app/hints.ts` and the `live` poll |

## Tier 2: real services (Docker)

`tests/integration/`: `test_shared_sessions_real_postgres.py`, `test_approval_mark_real_postgres.py`, `test_system_run_real_stack.py`, `test_hint_bus_real_redis.py`.

## Tier 3: manual

1. **Sharing.** Set `SHARED_SESSION_DOMAINS` and one role of each kind, restart the API and the workers, and sign in as an approver, a reader and somebody with neither. Follow Scenario A of the spec.
2. **A system run.** Give a user of the tenant a role in `SYSTEM_RUN_ROLES`, name a domain in `SYSTEM_RUN_DOMAINS`, and send the request in [contracts/system-runs.md](contracts/system-runs.md) twice. The second answers
   `started: false`. The mail demo ([specs/033](../033-team-mailbox/quickstart.md)) does this end to end.
3. **Hints.** Set `HINTS_ENABLED=true`, recreate the API and the workers, open two browsers on one team conversation, and send in one: the other follows at once.

## Not verified

### Shared conversations (031)

- **A real Casdoor token was read (2026-12-07) and it overturned an assumption:** the bootstrap's `JWT-Standard` format carries **no `roles`**, so the feature could never have worked on a bootstrapped stack. The chat API's applications are now `JWT-Custom` with the fields in `API_TOKEN_FIELDS`; a throwaway user holding a role then signed in, and authlimit (built from this branch) signed an identity with `roles=['…']`, through the authorization-code sign-in and through the refresh grant (research.md, finding 9). The Role struct's fields as Casdoor writes them are `owner`, `name`, `displayName`, `isEnabled` and others, and the reading stays defensive. Still not run: a person with a role through the **web client** (the browser part of the sign-in), and an existing stack after `make front-door-bootstrap` (people must sign in again).
- **Whether the planner uses the new index** was not measured. The SQL itself ran against a real Postgres (`tests/integration/test_shared_sessions_real_postgres.py`: the tenant and domain boundaries, the order and limit, that a teammate's mark lands on the owner's row, that the index script applies twice and the index exists); the statement text is also pinned (`tests/adapters/outbound/postgres/test_sessions_shared_sql.py`). No `EXPLAIN` on a large table was run.
- **The web client was driven in a real browser (2026-12-07), and it found a defect jsdom had not:** a reader who opened a team conversation that was paused was shown the pause card with **Approve** and **Decline**, above the correct read-only note; the server refused the answer, but the page offered it. `App.tsx` passed the card to everyone and only the composer read `access`. The card now takes `canDecide` (false when `access.canApprove` is false): the same text, a line saying only the team's approvers can answer it, no buttons and no Enter/Esc shortcuts (`web/src/app/App.test.tsx`, `web/src/features/chat/ui/turn.test.tsx`; the page test fails without the gate). The run: a Chromium on the real API, workers, Postgres, Redis and Qdrant of `tests/integration/test_system_run_real_stack.py`, with the sign-in replaced (the page held a made-up token and a request handler added the signed identity the door would have), so **the real Casdoor sign-in redirect in the browser was not exercised.**
- **Two people answering at once** was reasoned about (the existing `approval_id` check: the second answer is `approval_superseded` and runs nothing), not raced. **Two people sending to one running thread** is unchanged and untested.

### System runs (032)

- **A system run was never started through the real door with the real route.** The token path above was measured up to authlimit's `/v1/check` for `POST /v1/system-runs` (200); the API process on this branch was not behind the door in that run.
- **End to end (added after the first draft):** `tests/integration/test_system_run_real_stack.py` runs a system run in real processes: real Postgres and Redis, the API in identity mode, an agent worker, the real graph and tool, and `loadtest/fake_llm_server.py` as the model (it decides on `create_ticket`, a `mutating` tool). Seven tests, all passing locally: the write pauses and is listed to an approver; a reader reads and cannot answer, and the runner cannot answer its own run (a mutation of that rule makes the test fail with a 200); a person with no role finds nothing; a redelivered event starts nothing; the approval writes the ticket once, **as the approver** (a resumed tool runs under whoever answered, so that is the name on the row); an unanswered pause is cancelled by the sweep with no write. **What it does not prove:** a real model choosing the write (the model is scripted), the real door (the test signs identities itself: the door's side was measured separately), the web client, and the team-channel notice on a real Slack.
- **The `cancel_run` call from the sweep's own process** now runs against a real checkpointer in `tests/integration/test_system_run_real_stack.py` (the pause is gone and nothing is written).
- **The web client** was not changed and not driven: a team run appears in the existing "Team" list for a role holder, and its pause in the approvals list, through the 031 code.
- **The caps are soft** and the window is from the last message (both above); no load was applied.
- **A system run's cost** is charged to the service account's tenant like any turn; a budget refusal ends the run with the usual error event and is not retried.

### Turn hints (035)

**Verified in a real browser** (headless Chromium, the built web client, a real API process on the host with `HINTS_ENABLED=true` and header auth, the dev Redis and Postgres; the worker's own `announce()` publishing; a synthetic conversation, removed after):
- the page opens `/chat/events` 0.1 s after loading;
- a `started` hint made the page's `GET .../live` begin 26 ms after the publish began, and a `settled` one its conversation-list refetch 29 ms after (the browser's own request start times, not the test driver's: a first reading of 0.5 s was the driver's, which blocked while a helper process exited and stamped each event when it caught up). The server's share, on a plain HTTP client, is about 1 ms after the publish returns (four samples);
- SIGTERM with a page holding a stream: the real API exited in 0.2 s (with `bye drain`, unit-tested; checked on a stand-in uvicorn app in Part 1, and now on the real app);
- with the API down, the page retried at 0.2, 1.3, 4.0, 8.6 and 23.4 s (the schedule above), reconnected 10.9 s after the API returned, and asked `live` again at `hello`.

**Not verified:**
- **The front door.** Nothing here went through Caddy and authlimit (`flush_interval -1` is set on the API proxy and was read, not exercised), nor identity mode with real roles: header mode carries no roles, so the browser check used the person's own conversation, which the page never polls. The slowed `live` poll is therefore proved by tests with timers (`live.test.tsx`), not seen in a browser, and a team conversation's audience (the domain channel) is proved by the pure rule and the route's tests, not by a browser.
- **Many open pages.** One reader task fans out to every queue in its process; its cost per message grows with the listeners on that channel. Unmeasured past a handful.
- **The per-person cap is per API process.** N replicas allow N times as many.
- **A role change reaches a stream only at its next reconnect** (up to `HINTS_MAX_AGE_SECONDS`).
- **A worker that dies between its terminal event and its hint** leaves the page to its safety poll.
- **A conversation that is deleted, and a notice written outside a turn,** have no hint; the 60 s polls are what show them.
- **The open conversation's transcript** is still not refetched when a teammate's turn settles that this page did not follow (as before: what is said after opening is kept by the chat store, and reading it again would show it twice).
- **No dashboard or alert** beyond the counters.

## Troubleshooting

| You see | It means |
|---|---|
| a 404 for a teammate | the domain or the role is not named, or their token is older than the role |
| no role in any token | the sign-in application is not `JWT-Custom` with the roles field; run `make front-door-bootstrap` and sign in again |
| 403 from `/v1/system-runs` | one of the refusals in the data model; the log line names it |
| 429 from `/v1/system-runs` | a cap: answer the waiting runs |
| 404 from `/chat/events` | `HINTS_ENABLED` is off for this process |
