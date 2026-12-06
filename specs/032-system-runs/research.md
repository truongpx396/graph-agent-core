# Research: what to take from other systems for a pipeline that starts an agent turn

Read on **2026-12-06**. The Anthropic help pages show only a relative date, so what is quoted is what they said that day. The Cowork pages and the quotations behind them are in [specs/031 research.md](../031-shared-sessions/research.md) (findings 1 to 7); this file adds only what changes the decisions of specs/032 and says which source each one rests on. A claim no page states is marked **not stated**.

## 1. The two things Cowork does not settle, and this feature has to

Cowork's scheduled tasks run as their own session and an "Always ask" tool on one "may wait for your answer or finish without the tool" (031, findings 1 and 2). The page does not say which, and it does not say **who** answers: a scheduled task belongs to one person, and "Sessions can't be shared with others" (031, finding 6). A team's mailbox has neither property, so two questions are ours to answer: who may be asked, and what happens when nobody answers.

**What we took.**
- *Who*: the approvers of the domain (specs/031), never the runner.
- *Nobody answers*: neither the page's "wait" nor "finish without" but a third, deterministic one: the pause is **cancelled** after the operator's window, the action never runs, and the team channel says so. A pause that waits for ever would block the open-run cap; one that finishes without the tool would hide that an action was skipped.

## 2. Advice to not schedule tasks that send messages

Cowork's own safety page advises against scheduling tasks that send messages, and names web content, email and documents as a prompt-injection vector (031, findings 5 and 7). A mail watcher is exactly the case the advice is about.

**What we took.** The answer is not to forbid it but to make the dangerous part a person's: the run may **read** and **propose**; a send is `outward` and pauses for an approver, and Principle II still forbids approving an `outward` call automatically. What the advice cannot cover on its own is the untrusted text reaching the model as an instruction, so the design removes it at the source: the opening message is built by the server from three checked fields and holds **none of the mail's text** (the agent reads it through a read-only tool, framed as untrusted).

## 3. Why a closed form, and not a model that is told to be careful

The alternative, which most agent frameworks take, is to put the event into the prompt and instruct the model to ignore instructions inside it. Cowork's own pages say a screening check "can miss risky actions" (031, finding 3), and the question that prompted this work says the same of retrieved documents ("the internal retrieval of uploaded documents can have malicious instructions anyway"). A rule enforced in code (a reference that cannot hold a sentence, a label that is one of six words, a playbook that must be a skill the domain already has, a gate keyed to a tool's declared tier) holds when the model is fooled. The model can still be fooled **inside** a read; what it cannot do is turn that into a write nobody approved.

**What we took.** Three checked fields, a body that refuses anything else (`extra="forbid"`), and a test that removes the three inputs from the message and asserts that exactly the fixed text is left.

## 4. One conversation per event, in the domain that owns the work

Specs/031 research finding 4 weighed one conversation for the whole mailbox against one per run and recommended per run, created only when the agent stage runs. The person who asked then said the same ("multiple on-demand sessions") and, separately, that an isolated inbox domain looked unnecessary.

Both follow from one fact about this graph: a paused conversation refuses a new message (`pending_approval`), so one shared conversation lets one unanswered proposal stall every other item. With a conversation per event a pause blocks only its own item, retention deletes each by its own age, and "which run sent that draft" has an answer.

**What we took.** A conversation per event, in **support, ops or sales** (whichever owns the work: the watcher picks the `X-Domain`), with the skills and tools that domain already has. Nothing in this repository needs a mailbox domain: the mailbox is a **source** of events, and each event is work for one of the domains that exist. The cost is that "the team's conversations" now live across domains, which is why the flag is per conversation (spec, edge cases) and a team's list is per domain.

## 5. Why the sharing flag is per conversation here and per domain in 031

Specs/031 shares a **domain**: every conversation in it is the team's. That is right for a domain that exists for the team (the first design's inbox). It is wrong for support, ops and sales, where people also chat privately: naming `support` shared would open every person's own chat to anyone with the role. So the flag moves to the conversation: it is written once, when a system run creates it, and a role opens a conversation only if it was created that way AND its domain is one runs start in. 031's domain-level sharing is unchanged and still available.

I could find no source for this beyond the repository's own constraint; it is the smallest change that makes "route into the domains that exist" safe, and the real-Postgres test is what shows the flag cannot be changed after the fact.

## 6. What the sources did not say

- Whether Cowork's scheduled runs can be answered by someone other than the task's owner: **not stated**.
- Whether any page describes a per-run cap or an expiry for an unanswered approval: **not stated**. The caps and the window here are this repository's own choice (30 an hour, 20 open, 24 hours), set from a mailbox's likely volume, **not measured**.
- A real service-account token through this repository's front door: **measured, 2026-12-07** (spec, "The service account"). Client credentials and the password grant are both refused by authlimit (wrong `owner` and no roles; the client id as audience); a Casdoor user of the tenant signed in once and kept by the refresh grant carries the role and is accepted.
