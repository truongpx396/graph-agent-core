# Feature Specification: autonomous mode, beside the normal one

**Feature Branch**: `feat/autonomous-mode`

**Created**: 2026-12-01

**Status**: Built, awaiting the maintainer's sign-off: it amends constitution Principle II (3.0.0), and merging the pull request is that sign-off.

**Input**: "consider add 'autonomous run' mode compared to 'normal run' mode to automate some kind of write operations..or other kind of operations without asking for HITL in suitable cases"

## Why

Every write waits for a person. For small, internal, additive records (a follow-up comment on a ticket, a note of what a lead said) the card is a click that decides nothing, and a person logging many of them pays for it each time.

The same gate is what stops a poisoned document from steering a real write, so the mode is narrow, off until two people turn it on (the operator, then the person for one message), and falls back to asking whenever it is unsure.

## User Scenarios & Testing

### User Story 1 - Routine records are written without a card (Priority: P1)

1. **Given** an operator who named `log_lead_interaction`, **When** a person sends a message with autonomous mode on and the agent logs the lead, **Then** it is written with no pause, and the step says "without asking".
2. **Given** the same message with the mode off, **Then** the turn pauses as before.

### User Story 2 - Everything else still asks (Priority: P1)

1. **Given** autonomous mode, **When** a call is `outward`, or a write the domain or the operator did not name, **Then** the turn pauses, for the whole batch.
2. **Given** a conversation that has made any `outward` call, **When** a listed write follows, in that turn or any later one, **Then** it pauses.
3. **Given** more writes than `MAX_AUTO_APPROVALS_PER_TURN`, **Then** the next one pauses.

### User Story 3 - Nobody gets it who did not ask (Priority: P1)

1. **Given** a message sent with the mode on, **When** the next one is sent with it off, **Then** that turn asks.
2. **Given** an unattended caller, a registered platform's user, `require_approval` or `read_only`, **Then** the flag does nothing.
3. **Given** a paused turn, **When** the operator's list or the code changes before the person answers, **Then** their answer still decides.

### Edge Cases

- No operator setting: the card lists nothing, the web page shows no switch, and `autonomous` does nothing.
- A turn continued after a worker died keeps the decision that was checkpointed.
- A declined `outward` call still ends the mode for that conversation.

## Requirements

### Functional Requirements

- **FR-001**: `ChatRequest.autonomous` (default false) MUST apply to the turn it was sent with and to no other.
- **FR-002**: A write MAY run without a person only if its domain lists it, the operator names it (`AUTO_APPROVE_TOOLS`, empty by default) and it is `mutating`. A listed tool of another tier MUST stop the graph being built.
- **FR-003**: An `outward` call MUST always ask, and so MUST everything after one in the same conversation.
- **FR-004**: A turn MUST approve at most `MAX_AUTO_APPROVALS_PER_TURN` writes (default 3).
- **FR-005**: The decision MUST be made when the model asks for the calls and checkpointed with them, never recomputed at the gate.
- **FR-006**: Each such write MUST be marked on its step (`tool_start.auto_approved`), logged with the tool and call id, and counted (`agent_auto_approval_total`), with an alert on a burst.
- **FR-007**: `GET /v1/runtime` MUST say which tools an autonomous turn runs without asking here, so a client offers the mode only where it does something.
- **FR-008**: The web page's switch MUST be off on load and in another conversation, MUST name what runs without asking, and the message MUST show it was sent that way.

### Which tools are listed

A tool qualifies only if what it writes stays inside the deployment, only adds, is read back only by a call that asks for it (framed as untrusted data), and is never treated as instructions later.

| Tool | Listed | Why |
|---|---|---|
| `add_ticket_comment` (support) | Yes | A new row on a ticket, read back framed |
| `log_lead_interaction` (sales) | Yes | A new row on a lead, read back framed |
| `schedule_followup` | No | The daily sweep takes its note as the instruction for a draft it posts to the team channel |
| `add_note`, `remember` | No | The knowledge base and memory are brought into later answers unasked |
| `create_ticket` | No | With `escalation_reason` it notifies the team |
| `escalate_to_human`, `handoff_to_human` | No | They notify |
| `resolve_incident`, `mark_lead_lost` | No | They change a record |
| `log_incident` | No | The incident log is shared by every tenant |
| Every `outward` tool | Never | It leaves the deployment |

## Accepted risks

Merging accepts these.

- A hostile document, ticket note or lead note could get a comment or a lead note written before anyone sees it: at most the cap, only by these two tools, only on a turn the person switched on. Only an `outward` call ends the mode; what a read brings in, a search of uploaded documents included, does not.
- A comment can land on any ticket of the tenant, because the tool takes a ticket number. The same is true of an approved call today, but today somebody reads the number.
- A lead note written this way is later read, framed as data, by the follow-up sweep when it drafts a message for a follow-up a person approved.
- A person who closes the page during an autonomous turn is not told later what ran unasked: a reloaded conversation shows no steps. The log has it.
- A conversation that reached outside before this release, and whose call has since been summarized away, is not recognised.

## Success Criteria

- **SC-001**: With `AUTO_APPROVE_TOOLS` empty, every test of the approval gate behaves as before.
- **SC-002**: No `outward` call is ever approved without a person.

## Not built

- The CLI and Telegram cannot ask for it.
- The "without asking" mark is on the live steps only; a reloaded conversation shows no steps.
- No per-person or per-tenant permission: the operator's list applies to every native person of the deployment.
