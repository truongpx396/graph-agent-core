# Feature Specification: turn hints, a stream that tells an open page a turn started, so it stops asking

**Branches**:
- PR A `feat/turn-hints-stream`: the audience rule, the bus, the publisher in the worker, `GET /chat/events`, the front door's route entry, the drain on stop. Off by default.
- PR B `feat/turn-hints-web`, after A: the web client reads the stream and keeps a slow poll behind it.

**Date**: 2026-12-09 | **Status**: Part 1 built, Part 2 not started, see "Not verified"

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

## Part 2 (PR B, not in this change)

The web client opens the stream when signed in and reconnects after `bye` or an error with exponential backoff and jitter (a deploy ends every stream at once). On `hello` and `resync` it refetches what it shows; on `started` for the open conversation it asks `live` and follows (`useLiveTurn`, `web/src/features/chat/model/live.ts`); on `settled` it invalidates the conversations and approvals queries. The slow poll of 165 stays behind it as the safety net (five minutes while the stream is up, the backoff of 165 while it is down or 404), so a deployment with hints off behaves as today. The stream is opened by one module and read by the features along the edges `web/src/test/architecture.test.ts` allows.

## Rollout

`HINTS_ENABLED=false` by default: the route is a 404 and nothing is looked up or published. Turn it on in dev with Part 2 and watch `agent_hint_published_total` (a rising `failed` or `no_session`), `agent_hint_resync_total`, and opened minus closed streams per replica. Production follows once a deploy has been watched to drain.

## Not verified

- **A real browser through Caddy and the front door.** The route is tested as a function and the bus on a real Redis; nothing here has had a page hold the stream through `caddy-gateway` and `authlimit` (Caddy's `flush_interval -1` is set on the API proxy and was read, not exercised).
- **The drain was shown with the real uvicorn 0.52.4 on a stand-in app** (SIGTERM with a stream open: `bye` and exit in 0.3 s with the hook; still running after 15 s without it), not on this API container.
- **Many open pages.** One reader task fans out to every queue in its process; its cost per message grows with the listeners on that channel. Unmeasured past a handful.
- **The per-person cap is per API process.** N replicas allow N times as many.
- **A role change reaches a stream only at its next reconnect** (up to `HINTS_MAX_AGE_SECONDS`).
- **A worker that dies between its terminal event and its hint** leaves the page to its safety poll.
- **Notices** still ride their own 60 s poll.
- **No dashboard or alert** beyond the counters.
