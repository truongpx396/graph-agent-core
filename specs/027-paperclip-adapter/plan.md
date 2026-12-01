# Design: the Paperclip adapter

**Spec**: [spec.md](spec.md). Setup and limits: [integrations/paperclip/README.md](../../integrations/paperclip/README.md).

## Where it sits

```
Paperclip server ─ loads ─▶ adapter ── signs for the responsible user ──▶ Caddy ──▶ front door ──▶ API
        ▲                      │
        └── cards, status ─────┘   (Paperclip's API, with the run's own token)
```

It is a client of two HTTP APIs: this runtime's ([openapi.json](../../openapi.json), [docs/INTEGRATION.md](../../docs/INTEGRATION.md), the token in
[specs/026](../026-trusted-platforms/contracts/platform-token.md)) and Paperclip's. No new contract, and no change to the runtime.

## One run

1. No task: nothing to do.
2. With `approvals: ask`, read the task's cards. Where a card's addressee answered it and its pause still waits, send that answer to `/chat/resume`
   signed as them, and report the result.
3. Otherwise act as the responsible user. A pause of theirs that waits: make sure its card is there. Else send what is new, as one turn with the
   run's id as `replay_key`.
4. A pause becomes a card. An answer becomes the task's comment and status.

The conversation id is a digest of company, agent, task, person and domain, so no two people ever share one.

## A card

`request_confirmation`, `resolverPolicy: human_only`, addressed to the person, waking the assignee. Its idempotency key is
`gac:v1:<approval_id>:<run id>:<user>`. The runtime's `approval_id` is a digest of exactly the calls and arguments, and the adapter rebuilds the card
from the waiting pause before passing an answer on, so what was accepted is what runs.

## Read from Paperclip's source (commit bc98abda)

| Fact | Consequence |
|---|---|
| A new confirmation card expires the same agent's older pending ones on the task | One waiting card per task and agent |
| No card can be answered on a closed task | FR-006 |
| Only the addressee can resolve a card; an agent can relay a person's reply, marked with the agent's id | FR-003 reads both fields |
| A card mentioning merged pull requests can be accepted by Paperclip itself, with no user | Refused: no resolving user |
| Comments render remote images | Image syntax is broken before posting |
| In local trusted mode every unauthenticated caller is `local-board` | FR-005 |

## Choices (change any)

| Question | Chosen |
|---|---|
| Where the connection settings live | The operator's file (FR-001), not the agent's settings |
| A language | TypeScript, because Paperclip loads Node modules into its server |
| Dependencies at run time | None: Node's `fetch` and `crypto`. Paperclip's types are a development dependency |
| A waiting pause that can no longer be answered | Cancelled, and said so |

## Constitution check

- **I, tenant isolation**: the tenant is the operator's, by company; the conversation id includes company and person; the front door enforces the
  registration's list.
- **II, mandatory approval**: no pause is skipped. The adapter is the "registered platform delivering the answer of the user it signed for": FR-003
  and FR-005 are how it keeps that promise. The promise holds only while nothing else on the host can read the key; the README says so first.
- **III**: no tool is added.
- **IV, exactly once**: the turn carries a `replay_key`; an answer is never re-sent (FR-004); the runtime's own guard covers a repeated call.
- **V, bounded and observable**: a time limit that stops the turn, retries bounded, failures classed for Paperclip (transient or configuration), tool
  calls in the run's log.
- **VI, untrusted content**: the card's text is fenced, hidden characters are shown as codes, images are defused (FR-007).
- **VII, tests**: its own tests replay the runtime's recorded exchanges; CI job `paperclip-adapter`.
- **VIII, honest gaps**: the README's "What it does not do".

## Complexity Tracking

| Violation | Why needed | Simpler alternative rejected because |
|---|---|---|
| A program in TypeScript outside `services/` and `web/`, with no Dockerfile. "Architecture & Technology Constraints" allows another language for a *deployable program* (with a Dockerfile) and for browser code | It is neither: Paperclip loads it into its own server, so there is no image to build | A Python process behind Paperclip's `http` adapter: that adapter gives no run token, no cards and no result, and it would be a service to deploy. The other "Non-Python services" rules are kept: own directory and lock file, own tests and CI job, no import either way, a boundary test |

The constitution was not amended. If this reads as a deployable program, it needs an amendment first.
