# Feature Specification: turn hints, a stream that tells an open page a turn started, so it stops asking

**Branches**:
- PR A `feat/turn-hints-stream`: the audience rule, the bus, the publisher in the worker, `GET /chat/events`, the front door's route entry, the drain on stop. Off by default.
- PR B `feat/turn-hints-web`: the web client reads the stream and keeps its polls behind it, and `stream.cancel_run` publishes `settled` (found while building it, below).

**Date**: 2026-12-09 | **Status**: Part 1 merged (#372), Part 2 built (this change); see "Not verified"

## Why

RUNTIME_PATTERNS.md 165 let a person watch a turn they did not start (a system run, a teammate's message, a pause answered from Slack) by asking `GET /chat/sessions/{id}/live` every few seconds. A trace of the mail demo showed the cost: the browser log was flooded with `live` answers of `null`. Backing the poll off (5, 10, 20, 40, then 60 s) removed the flood and left the cause: a page asks because nothing tells it, and the worker that starts a turn knows the moment it starts.

**Options considered**, each judged against what this system already runs (Postgres, Redis, FastAPI behind Caddy and the authlimit front door, several API replicas, one tenant's people reading each other's conversations only by role):

| | Latency | Cost at 1,000 open pages | New moving parts | Verdict |
|---|---|---|---|---|
| Poll with backoff (165, as shipped) | up to 60 s | about 17 cheap requests a second | none | right as a step one, and kept here as the safety net |
| Long poll (`/live?wait=25`) | immediate | 40 requests a minute, 1,000 held connections | a blocking read per page | a connection per page on Redis, and a poll per page is still one request each |
| **One server-sent event (SSE) stream per page, carrying signals** | immediate | 1,000 held connections, ONE Redis connection per API process | an audience rule, a bus, drain, bounds | **chosen** |
| WebSocket | immediate | as SSE | a second protocol through the front door; the page never sends anything | SSE is the same thing over plain HTTP |

**The pattern is "signal, then fetch".** The stream carries a kind and two ids. The page asks the API, as itself, for anything it wants to know, so a hint that is late, repeated or wrong can show nothing, and a lost one costs the page a wait for its safety poll. That is what makes push reliable without making it exactly-once.

## What it is

`GET /chat/events` (a `read` at the front door, contract 4.18.0). `data: <json>` frames, each with a `type`, as every stream here (`app/adapters/inbound/api/events.py`):

| Frame | When | What the page does |
|---|---|---|
| `hello` | the stream is listening; carries `max_age_seconds` and `keepalive_seconds` | refetch what it shows (the gap before this is unknown) |
| `hint` `started` | a worker began a turn, resume or summary in a conversation the person may read; its events can be read now | ask `GET /chat/sessions/{id}/live`, and follow the turn |
| `hint` `settled` | it ended or paused | refetch the lists (conversations, approvals) |
| `hint` `resync` | this reader fell behind, or the server's connection to Redis dropped and came back | refetch everything shown |
| `bye` | `age`, `drain` or `unavailable` | reconnect after a wait with jitter; not an error |

`: keepalive` comments while it is silent. 404 while the deployment has `HINTS_ENABLED` off (the page polls instead), 429 past `HINTS_MAX_PER_PERSON`, 503 while the API is stopping.

## Who hears what (Constitution Principle I)

A hint about a conversation must reach a person exactly when they may read it. Checking every reader on every event is one lookup per reader per hint, so the rule is split in two and the halves meet in a channel name (`app/core/hint_audience.py`, pure, like `session_access.py`):

- **Publish to** the conversation's owner's channel, and to its domain's channel when `AccessRules.opens(domain, conversation_shared)`.
- **Listen on** your own channel, and on the channel of each domain where `may_share(domain)` and your verified roles give you a standing there.

`tests/core/test_hint_audience.py` runs both halves and `session_access.decide(READ)` over every combination of six rule sets, three domains, shared or not, two owners, two tenants and seven role sets (1,008), and requires the same answer. Weakening either half fails it (checked by hand). A channel is a digest of `["person"|"domain", tenant, id]`: an id containing a separator cannot name another's channel, and no tenant or person id is written to Redis. The owner and "is it the team's" come from the conversation's row, never from the job's ctx (a teammate's turn is sent with the teammate's). A hint carries no title, message, tool or argument.

## Where it is published

The worker (`app/adapters/inbound/workers/agent_worker.py`), through `app/agent/runtime/hints.py`:
- `started` right after it has published its "started" event, which is what `/live` reads. Told earlier, a page would ask, hear "nothing yet" and wait for its poll. Every job kind that takes a job goes through `_take_job`.
- `settled` after the terminal event and the lock's release, error event included, and not for a job that was withdrawn or found its conversation busy.
- Never raises, bounded to 2 s, counted (`agent_hint_published_total{kind,outcome}`): a notification beside a turn must not be able to fail it.

## The bus

`HintBus` (`app/ports/outbound/hints.py`), adapter `app/adapters/outbound/redis/hints.py`.

- **Pub/Sub, not a stream.** A hint is a signal the page can recompute, so nothing is stored: no `MAXLEN` to tune, nothing on the queue's `noeviction` Redis, no cursor to keep, and no `Last-Event-ID` (a reconnect refetches, which it must do anyway). A stream would add replay for a signal that does not need it.
- **One connection per API process.** A subscribed Redis connection can do nothing else, so one per page would be one per tab. A reader task owns it and hands each message to the bounded queue of each page listening; a channel is subscribed with its first listener and dropped with its last; with none the connection is closed. A thousand pages are a thousand queues.
- **A slow page costs a bounded queue, not memory.** A full queue is replaced by one `resync`. A dropped connection to Redis sends every reader one `resync` (redis-py subscribes again by itself; what was published in between is gone).
- **At most once, and once.** A hint a person receives on two channels (the owner of a team conversation who also approves) is delivered once: every publish carries an id.

## What bounds a stream

| Bound | Why |
|---|---|
| `HINTS_MAX_AGE_SECONDS` (600): the server ends it with `bye` | the front door verified roles once, at connect; this is when they are read again and the longest a revoked person keeps hearing hints. It also spreads reconnects after a deploy. |
| `HINTS_MAX_PER_PERSON` (5), a 429 | the front door bounds how often a person may connect; this bounds how many they may hold. Per API process. |
| a stop signal ends every stream with `bye` (`drain.py`) | uvicorn waits for every open connection before it runs the lifespan shutdown (read in 0.52.4: no timeout unless `timeout_graceful_shutdown`), so each deploy would wait out the 60 s grace period and be killed. |
| `HINTS_QUEUE_SIZE` (64) per reader | see the bus |
| `HINTS_KEEPALIVE_SECONDS` (20) | below the shortest idle timeout in front of the API |

What a stream acquires (its place in the per-person count, its subscription) is released by the response's own `__call__`, so a disconnect at any point, before a byte is sent included, returns it. Opened and closed streams are counted by reason (`agent_hint_streams_*`).

## Constitution check

- **I, tenant isolation (non-negotiable):** the audience rule is `decide(READ)` split in two and proved equal over the matrix above; channels are per tenant and never tenant-wide; the stream shows ids only and the page's every follow-up goes through `sessions.authorize`, so a defect here is a wrong signal and not a disclosure. A person in another tenant never hears it whatever their roles (tested through the real route).
- **II, approval (non-negotiable):** untouched. No tool, no approval path, no write; a hint decides and shows nothing, and a page that hears `settled` for a pause learns of it by the same `GET /chat/approvals` as before.
- **IV, exactly-once:** no side effect. A repeated, lost or late hint changes nothing but when a page looks.
- **V, bounded, observable failure:** every bound above; every degrade (a failed publish, a resync, a refused stream) is counted; a broken bus ends a stream with `bye unavailable`, never a 500 inside an open one, and never fails a turn.
- **VI, untrusted content is data:** a message on a channel is decoded as a closed shape and anything else is dropped; `resync` is made by the reader and a publisher cannot force one.
- **VII, tests:** the pure rule exhaustively; the publisher, the worker (the order against the results stream, a failing bus, a withdrawn job); the bus against a fake, and again against a real Redis including the dropped connection; the route's frames, who hears what end to end, every bound and every leak.
- **VIII, honest gaps:** below.

## Part 2: the web client (PR B)

`web/src/shared/api/hints.ts` is the reader (no React; the link's state is a small store the features read), `web/src/app/hints.ts` is the one place that maps a hint to what the page refetches, and `web/src/app/refresh.ts` is the list a settled turn refreshes, shared with `app/wiring.ts` so a turn of this page's own and one heard from the server cannot drift apart.

- **At `hello`** it refetches everything it shows (the gap before the stream was listening is unknown). **`started`**: `GET /chat/sessions/{id}/live` for the conversation that is open (the store then follows the turn, as in 165) and the conversation list (a run a pipeline started is new there). **`settled`**: what a turn of its own would refresh. **`resync`**: all of it, `live` included.
- **Connecting again.** After `bye age`, a spread of up to 2 s. After a failure a wait that doubles from 2 s to a cap of 30 s, half fixed and half random (never at once, and a deploy's herd is spread); a `Retry-After` is honoured. A stream that never said hello, said `unavailable` or died within 20 s counts as a failure; one that lived longer starts over. A 404 (hints off, or an API older than hints) and a 401 stop it for good: the page polls as it did. A different person is a different stream, because the server reads who they are only at connect.
- **What slows.** Only the `live` poll, to five minutes while the stream is up (and back to the backoff of 165 the moment it is not): it is the one poll a `started` hint replaces completely. The conversation list, the approvals and the notices keep their 60 s. The first draft of this spec slowed all of them; that would have left a deleted conversation, a notice written outside a turn and an expired pause stale for five minutes, because none of those is a hint.
- **Found while building it:** the stop button and the expiry sweep end a paused run through `stream.cancel_run`, with no worker job, so no `settled` was ever published for them: every other page's approvals list kept the pause until its poll. `cancel_run` now announces `settled` (regression test: it fails without the line). The contract also did not say that `bye` can carry `unavailable`, which the route has sent since 4.18.0; documented in 4.18.1.

## Rollout

`HINTS_ENABLED=false` by default: the route is a 404 and nothing is looked up or published. Turn it on in dev (`HINTS_ENABLED=true` in `.env`, then recreate the API and the workers with `up -d`: `restart` does not read the environment again, and a container does not read `.env` at all, only what `deploy/dev/app.yml` passes) and watch `agent_hint_published_total` (a rising `failed` or `no_session`), `agent_hint_resync_total`, and opened minus closed streams per replica. Production follows once a deploy has been watched to drain.

## Verified, and not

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
