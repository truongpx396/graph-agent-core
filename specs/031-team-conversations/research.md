# Research: Team Conversations, System Runs and Turn Hints

**Feature**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

The numbered sections are the original research of 031 and 032, unchanged: "finding 9" in 031's text is section 9 of part 1. Part 3 was written on 2026-12-27 from the 035 spec.

## Research: what other systems do about shared work, approvals and unattended runs

Read on **2026-12-06**. The Anthropic help pages show only a relative date ("Updated today", "Updated yesterday"), so what is quoted here is what they said on that day and may have moved since. Every quotation is verbatim and is followed by the page it came from; a claim that no page states is marked **not stated**, and a claim I could not source is marked as such. Nothing here is a statement about how Cowork works inside: only about what its pages say.

The four Cowork pages are:

- **Schedule**: <https://support.claude.com/en/articles/13854387-schedule-recurring-tasks-in-claude-cowork>
- **Safely**: <https://support.claude.com/en/articles/13364135-use-claude-cowork-safely>
- **Google**: <https://support.claude.com/en/articles/10166901-use-google-workspace-connectors>
- **Start**: <https://support.claude.com/en/articles/13345190-get-started-with-claude-cowork>

Each finding ends with **What we took**, because a lesson that changes no decision is only trivia.

### 1. A scheduled run is its own session

> "Each scheduled task runs as its own Cowork session." (Schedule)
> "Review upcoming and past runs by clicking "Scheduled" in the left sidebar on any surface." (Schedule)

The runs are listed in one place, not mixed into the person's other sessions.

**What we took.** An unattended run is a conversation of its own, found on a list of runs. Specs/032 and 033 create one **only when the agent stage actually runs**, not on every poll (finding 4 weighs the alternative).

### 2. A tool that needs approval, on a run nobody is watching

> "If you've set a connector tool to "Always ask," or your organization requires approval for it, a scheduled task that uses it may wait for your answer or finish without the tool." (Schedule)
> "When your organization requires approval for a tool, you can't allow it for all scheduled runs." (Schedule)

The page does not say which of "wait" and "finish without" happens. That ambiguity is the lesson: a team that cannot predict whether a run will pause or skip the action cannot plan around it.

**What we took.** The constitution already chose, and chose the deterministic one: an unattended caller **auto-declines** a pause and cron jobs never enter the agent loop (Principle II). Nothing in this feature changes that. A person opens the shared conversation and asks the agent to work the queue; that turn is attended, so a pause is answered by an approver instead of being declined.

### 3. Who may turn the approvals off, and what the Gmail connector asks

> "Send, reply to, and forward emails from Gmail. By default, outside Auto mode, Claude asks for your approval before each of these actions." (Google)
> "On Team and Enterprise plans, owners decide whether members can allow these actions to run without asking each time." (Google)
> "In Auto mode, these actions can run without asking you, unless an automated check flags them as risky or your organization requires approval." (Google)
> "The check can miss risky actions." (Google)
> "Connector tools you've set to "Always allow" aren't screened, unless the connector marks the tool as destructive." (Safely)
> "On Team and Enterprise plans, your admin controls whether "Automatically approve" is available to your organization and whether new tasks start in it." (Start)
> "Auto (rolling out as the default on Pro, Max, Ultra, and Team plans) and Manual (default on Enterprise plans, except in the Cowork side panel in Chrome)." (Start)

Two lessons. First, the switch that turns approvals off belongs to an **organization role** (the pages say "owners" in one place and "admin" in another and do not reconcile them), not to each member. Second, Auto mode can run a send without asking and the page itself says its check "can miss" a risky one: a model-based screen is a convenience, not a gate.

**What we took.** The same shape, stricter. The only switch that lets a write run unasked is the **operator's** (`AUTO_APPROVE_TOOLS`, empty by default), and an `outward` call (a send, a post, a web search) is never approved that way at all (Principle II, specs/028). A member's role in this feature can **answer** a pause; it can never remove the pause.

### 4. One session or a session per run

Two inputs. The first is Cowork's own behaviour (finding 1). The second is a claim pasted into the conversation: that production teams run a **separate session per autonomous run**, with a table of session strategies and four ways to carry continuity between runs (external state, event payloads, shared memory or a vector store, and parent-child trace ids). **That text named no source, so it is an assertion, not evidence**; I only used it to ask what would break in this repository if we did the opposite.

What would break with **one conversation for the whole mailbox**, checked against this code:

- **A pause blocks the thread.** A paused conversation refuses every new message with `pending_approval`. One proposal waiting for an approver at 09:00 would stall the next hour's triage, every other proposal and every other teammate's question behind it.
- **The context grows without bound.** Every run's tool output and every teammate's message lands in one checkpoint. Compaction exists (a 250k-token trigger) but my own notes record that the summarizer is handed full old tool results the trigger never counted, and that no real 250k compaction has been observed.
- **Retention.** `retention.py` deletes a conversation by its inactivity window; one long conversation is either never deleted or deleted for everyone at once.
- **Attribution is muddier.** "Which run sent that draft?" has no answer when every run is the same conversation.

What would break with **a session per run**, and what the user asked for: the list grows ("I don't want to be flooded by a lot of sessions"). A quiet day must create none.

**What we took (confirmed since by the person who asked: "multiple on-demand sessions", and no domain of its own, see specs/032 research.md, finding 4).** Per-run conversations created only when the agent stage runs, in **the domain that owns the work**, so the team looks in the domain it already works in and the volume is the number of runs that needed the agent, not the number of polls. Continuity comes from **our own tables** (the triage rows), not from a conversation's memory. This is the one place where the evidence argues against what was first asked for (one session); it was put to the user before 032 was built, and this feature does not depend on it: shared access works the same for one conversation or a hundred.

### 5. Web search is not under the network controls

> "Network egress permissions don't apply to the web fetch or web search tools or MCPs, including Claude in Chrome." (Safely, and the same sentence in Start)
> "Team or Enterprise plan owners can turn off web search for Cowork and Chat in Organization settings > Capabilities" (Safely, Start)
> "Auto mode applies to all of your existing connectors, plugins, the built-in browser, Claude in Chrome, and some Cowork actions like fetching websites." (Start)

So web search is **not stated** to need approval on these pages, it is outside the egress allow-list, and an owner can switch it off. A reader may fairly say "Cowork lets web search be autonomous": the pages support "it is not gated by the egress rules and is covered by Auto mode's fetching", not "it never asks".

**What we took.** Here `web_search` is `outward` (docs/TOOL_PATTERNS.md 87: the query is model-written text sent to a third party and every call costs a credit), so it **asks, and constitution Principle II forbids approving an `outward` call automatically**. An opt-in auto-approval for one tool is a real option, but it is an amendment of its own (off by default, per domain, capped per turn, a bound on the query, marked on events, logged and counted), and Cowork's own safety page names the risk it would carry: "Web content is a primary vector for prompt injection attacks—malicious instructions can be hidden in websites, emails, or documents Claude reads." (Safely). A mailbox agent reads attacker-written mail and would send the model's own query text out. **Recommendation for 032: leave it off for the inbox**, and keep the option as a separate change.

### 6. Sessions cannot be shared; this feature shares them anyway, by role

> "No session sharing: Sessions can't be shared with others, but you can share individual artifacts you create during a session." (Start)

The Google page mentions "shared projects" ("This option will be disabled for shared projects"), so projects can be shared; the sharing rules for projects were not read.

**What we took.** Cowork's default is also ours (nothing is shared until an operator says so). What differs is that a team's mailbox is by nature a team's, so sharing exists, but narrowly: one **domain**, **named roles**, a tenant boundary that never moves, and a rule that a reader reads. A pause is the one thing a shared session adds that an artifact does not have, which is why the answer is gated by role rather than shared with everyone who can read.

### 7. Advice for scheduled work and for untrusted content

> "Avoid sensitive data and consequential actions. Don't schedule tasks that access sensitive files, send messages on your behalf, make purchases" (Safely)
> "A prompt injection attack occurs when malicious instructions are embedded in external content that Claude reads as part of a legitimate task." (Safely)
> "In any mode, stay close to tasks with real-world consequences, and stop the task if something looks off." (Safely)

**What we took.** Both pieces of advice are what the constitution already encodes (an unattended job is a fixed pipeline; text from outside is data). They fit the mailbox exactly: the watcher reads and classifies and posts; it does not send. Anything that sends, to a customer or a channel, happens in an attended turn, as a pause an approver answers.

### 8. Alternatives for the access rule

| Option | Why not (or why) |
|---|---|
| A table of who may open which conversation (a per-conversation access list) | The most flexible, and a second source of truth that must be kept in step with the sign-in server's own people, with a UI to edit it and a way to audit it. Nothing in this use case needs one conversation private and another shared in the same domain. Left as a gap in the spec. |
| A boolean "admin" on the person | Cannot say "may read but not answer", which is the user's own case. |
| **Roles from the token, a domain named by the operator, default-deny (chosen)** | One source of truth (the sign-in server, which already revokes people), nothing new to administer in this app, and the whole rule fits one pure function with a matrix test. The cost: a role change waits for the person's next token. |
| Roles stored in our database, set through an API | A second place to grant and revoke; an app that can grant approval can be argued into granting it. Rejected for the same reason Principle II keeps the answer out of the model's reach. |

The rule is **role-based access control** (what each role may do: the matrix in the spec) with **attribute conditions** the role does not carry (the caller's tenant and person, the conversation's tenant, owner and domain, and the operator's switches). That is the usual shape of attribute-based control; I describe it from general practice, not from a source I read for this work. Two choices follow general practice and are tested: **default-deny** (anything unknown is a refusal) and **a forbidden object looks missing** (the same 404), so the API does not confirm that a conversation exists to someone who may not open it.

### 9. Where a role is in a Casdoor token

Read from Casdoor's source at v4.24.0, `object/token_jwt.go`: <https://raw.githubusercontent.com/casdoor/casdoor/v4.24.0/object/token_jwt.go>. In the default JWT format `roles` is a **list of role objects** (an `owner` and a `name`, and I believe an enabled flag and members: the `Role` struct itself was not read). The JWT-Empty format omits roles; JWT-Custom includes them only if selected.

**What we took.** authlimit accepts either shape (a list of names, or a list of role objects), keeps a role object only if its `owner` is the **token's own tenant** and it is not disabled, and bounds the names (plain ASCII, 64 characters, 32 of them).

**Measured on a real token, 2026-12-07 (the pinned Casdoor, a throwaway user in the `ecorp` organization holding a role, a throwaway copy of the chat API's application):**

| Token format | `roles` in the access token | in authlimit's signed identity |
|---|---|---|
| `JWT-Standard` (what the bootstrap made) | **absent** | absent |
| `JWT-Custom`, fields `Owner Name DisplayName Email Roles` | a list of objects `{owner, name, isEnabled, …}` | `roles=['<name>']` |
| `JWT` (the default) | present, with ~85 claims including `password`, `passwordSalt`, `totpSecret` | not used |

The refresh grant returns the same claims in the same format, with the audience the sign-in asked for. In `JWT-Custom` the claim `name` is the **login name** and the person's name is `displayName`, so authlimit and the link pages read `displayName` first. What was not tried: the Casdoor admin UI path to set the fields by hand in a production Casdoor, and a role granted through a group or a permission instead of the role's own user list.

### 10. What this repository's own history decided

- **Specs/026 (trusted platforms), constitution 2.0.0.** Widening who may answer a pause was a MAJOR amendment, and this one is the same kind of change, so it is also a MAJOR (4.0.0) under the constitution's own rule, not the MINOR first proposed.
- **Specs/028 (autonomous mode), constitution 3.0.0.** Merging the pull request is the maintainer's sign-off: the status line of the spec says so, and this spec does the same.
- **Pattern 86 and `AUTH_MODE=identity`.** The API trusts only the identity the front door signs. A role is one more claim in it, never a header.
- **#357.** A container does not read `.env`: a new setting must be passed in `deploy/*/app.yml`, or setting it in `.env` limits nobody. All four new settings are.
- **Principle IV and the existing `approval_id` check.** Two approvers answering the same pause need no new mechanism: the second answer is `approval_superseded` and runs nothing.

### 11. What I could not find

- Whether a Cowork scheduled run can **send** email at all, and what a person is told when one is waiting for an answer: **not stated** on any of the four pages.
- Whether sub-agents carry different permissions from the agent that starts them, and how a skill's ordered steps are followed or checked: **not stated**.
- The claim, from a third-party guide I read earlier, that scheduled tasks have no event triggers (only a schedule): **not confirmed** on any official page, and not used here.
- Any absolute date for these pages.

## Research: what to take from other systems for a pipeline that starts an agent turn

Read on **2026-12-06**. The Anthropic help pages show only a relative date, so what is quoted is what they said that day. The Cowork pages and the quotations behind them are in [specs/031 research.md](../031-team-conversations/research.md) (findings 1 to 7); this file adds only what changes the decisions of specs/032 and says which source each one rests on. A claim no page states is marked **not stated**.

### 1. The two things Cowork does not settle, and this feature has to

Cowork's scheduled tasks run as their own session and an "Always ask" tool on one "may wait for your answer or finish without the tool" (031, findings 1 and 2). The page does not say which, and it does not say **who** answers: a scheduled task belongs to one person, and "Sessions can't be shared with others" (031, finding 6). A team's mailbox has neither property, so two questions are ours to answer: who may be asked, and what happens when nobody answers.

**What we took.**
- *Who*: the approvers of the domain (specs/031), never the runner.
- *Nobody answers*: neither the page's "wait" nor "finish without" but a third, deterministic one: the pause is **cancelled** after the operator's window, the action never runs, and the team channel says so. A pause that waits for ever would block the open-run cap; one that finishes without the tool would hide that an action was skipped.

### 2. Advice to not schedule tasks that send messages

Cowork's own safety page advises against scheduling tasks that send messages, and names web content, email and documents as a prompt-injection vector (031, findings 5 and 7). A mail watcher is exactly the case the advice is about.

**What we took.** The answer is not to forbid it but to make the dangerous part a person's: the run may **read** and **propose**; a send is `outward` and pauses for an approver, and Principle II still forbids approving an `outward` call automatically. What the advice cannot cover on its own is the untrusted text reaching the model as an instruction, so the design removes it at the source: the opening message is built by the server from three checked fields and holds **none of the mail's text** (the agent reads it through a read-only tool, framed as untrusted).

### 3. Why a closed form, and not a model that is told to be careful

The alternative, which most agent frameworks take, is to put the event into the prompt and instruct the model to ignore instructions inside it. Cowork's own pages say a screening check "can miss risky actions" (031, finding 3), and the question that prompted this work says the same of retrieved documents ("the internal retrieval of uploaded documents can have malicious instructions anyway"). A rule enforced in code (a reference that cannot hold a sentence, a label that is one of six words, a playbook that must be a skill the domain already has, a gate keyed to a tool's declared tier) holds when the model is fooled. The model can still be fooled **inside** a read; what it cannot do is turn that into a write nobody approved.

**What we took.** Three checked fields, a body that refuses anything else (`extra="forbid"`), and a test that removes the three inputs from the message and asserts that exactly the fixed text is left.

### 4. One conversation per event, in the domain that owns the work

Specs/031 research finding 4 weighed one conversation for the whole mailbox against one per run and recommended per run, created only when the agent stage runs. The person who asked then said the same ("multiple on-demand sessions") and, separately, that an isolated inbox domain looked unnecessary.

Both follow from one fact about this graph: a paused conversation refuses a new message (`pending_approval`), so one shared conversation lets one unanswered proposal stall every other item. With a conversation per event a pause blocks only its own item, retention deletes each by its own age, and "which run sent that draft" has an answer.

**What we took.** A conversation per event, in **support, ops or sales** (whichever owns the work: the watcher picks the `X-Domain`), with the skills and tools that domain already has. Nothing in this repository needs a mailbox domain: the mailbox is a **source** of events, and each event is work for one of the domains that exist. The cost is that "the team's conversations" now live across domains, which is why the flag is per conversation (spec, edge cases) and a team's list is per domain.

### 5. Why the sharing flag is per conversation here and per domain in 031

Specs/031 shares a **domain**: every conversation in it is the team's. That is right for a domain that exists for the team (the first design's inbox). It is wrong for support, ops and sales, where people also chat privately: naming `support` shared would open every person's own chat to anyone with the role. So the flag moves to the conversation: it is written once, when a system run creates it, and a role opens a conversation only if it was created that way AND its domain is one runs start in. 031's domain-level sharing is unchanged and still available.

I could find no source for this beyond the repository's own constraint; it is the smallest change that makes "route into the domains that exist" safe, and the real-Postgres test is what shows the flag cannot be changed after the fact.

### 6. What the sources did not say

- Whether Cowork's scheduled runs can be answered by someone other than the task's owner: **not stated**.
- Whether any page describes a per-run cap or an expiry for an unanswered approval: **not stated**. The caps and the window here are this repository's own choice (30 an hour, 20 open, 24 hours), set from a mailbox's likely volume, **not measured**.
- A real service-account token through this repository's front door: **measured, 2026-12-07** (spec, "The service account"). Client credentials and the password grant are both refused by authlimit (wrong `owner` and no roles; the client id as audience); a Casdoor user of the tenant signed in once and kept by the refresh grant carries the role and is accepted.

## Turn hints (035)

### 035-R1. How does a page learn that a turn started?

**Decision**: one server-sent event stream for each page, carrying signals. The options, each judged against what this system already runs (Postgres, Redis, FastAPI behind Caddy and the authlimit front door, several API
replicas, one tenant's people reading each other's conversations only by role):

| | Latency | Cost at 1,000 open pages | New moving parts | Verdict |
|---|---|---|---|---|
| Poll with backoff (165, as shipped) | up to 60 s | about 17 cheap requests a second | none | right as a step one, and kept here as the safety net |
| Long poll (`/live?wait=25`) | immediate | 40 requests a minute, 1,000 held connections | a blocking read per page | a connection per page on Redis, and a poll per page is still one request each |
| **One server-sent event (SSE) stream per page, carrying signals** | immediate | 1,000 held connections, ONE Redis connection per API process | an audience rule, a bus, drain, bounds | **chosen** |
| WebSocket | immediate | as SSE | a second protocol through the front door; the page never sends anything | SSE is the same thing over plain HTTP |

**The pattern is "signal, then fetch".** The stream carries a kind and two ids. The page asks the API, as itself, for anything it wants to know, so a hint that is late, repeated or wrong can show nothing, and a lost one costs the page a wait for its safety poll. That is what makes push reliable without making it exactly-once.

### 035-R2. Pub/Sub or a stream?

**Decision**: Pub/Sub. A hint is a signal the page can recompute, so nothing is stored. **Alternatives considered**: a Redis stream, which adds replay for a signal that does not need it. **Evidence**: `plan.md`, "The bus".

### 035-R3. Which polls slow down?

**Decision**: only the `live` poll. **Alternatives considered**: all of them, the first draft; it would have left a deleted conversation, a notice written outside a turn and an expired pause stale for five minutes.
**Evidence**: `plan.md`, "Part 2: the web client".
