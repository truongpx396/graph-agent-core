# Feature Specification: a Paperclip adapter

**Feature Branch**: `feat/paperclip-adapter`

**Created**: 2026-12-01

**Status**: Built 2026-12-01 in `integrations/paperclip/`. Not run against a real Paperclip server.

**Input**: "first option and build the Paperclip adapter in this repo". The first option, as offered: only the Paperclip run's responsible user may
approve; the adapter acts for that user and passes an approval on only if that same person accepted the card; no change to the runtime.

## Why

Paperclip runs its agents through adapters. With one for this runtime, a Paperclip company can give a task to one of these agents and approve its
writes in Paperclip, without accounts here for its people (specs/026).

## User Scenarios & Testing

### User Story 1 - A task is answered (Priority: P1)

1. **Given** an agent of this type assigned to a task, **When** Paperclip runs it, **Then** the task is sent to the runtime as the run's responsible
   user and the answer appears on the task.
2. **Given** a later comment, **When** the agent runs again, **Then** only what is new is sent, in the same conversation.

### User Story 2 - A write waits for the person it is for (Priority: P1)

1. **Given** a turn that pauses, **Then** a card on the task says what would happen and only the responsible user can answer it.
2. **Given** that user accepts or declines, **Then** the answer is passed to the runtime, as that user.
3. **Given** anyone else's answer, an answer an agent relayed, or one Paperclip made itself, **Then** nothing is passed on.
4. **Given** an accepted card that does not say what is waiting, **Then** nothing is passed on and a new card is raised.

### User Story 3 - A company reaches only its own tenant (Priority: P1)

1. **Given** two companies on one Paperclip, **Then** each acts in the one tenant the host's operator gave it, whatever an agent's settings say.

## Requirements

- **FR-001** The server's address, the platform's key and each company's tenant and domains MUST come from a file only the host's operator writes,
  never from an agent's settings.
- **FR-002** Every request MUST be signed for the run's responsible user. With none, nothing is sent.
- **FR-003** An answer MUST be passed on only when the card is this agent's, its addressee resolved it themself, it is the newest card of that pause,
  it says what is waiting, and the pause it names still waits.
- **FR-004** An approval answer MUST NOT be sent twice by the adapter.
- **FR-005** Where no person can be asked (`approvals: unattended`; Paperclip without sign-in, unless the operator allows it), turns MUST be sent
  `unattended`.
- **FR-006** A task MUST NOT be closed while another pause on it waits for its card.
- **FR-007** Nothing the model wrote may be rendered by Paperclip in a way that fetches without a click, and what a card shows to be approved MUST
  be shown as plain text.
- **FR-008** A stop from Paperclip, or the run's time limit, MUST stop the turn in the runtime.
- **FR-009** No key or token may reach a log, a result or an error message.

## Success Criteria

- A task that needs one write is finished with one answer from the person on one card.
- No test can make the adapter pass on an answer FR-003 refuses.

## Assumptions

- The task is assigned to the agent, so that a card's answer wakes it.
- Paperclip is trusted to record who answered a card. Everything on the host that runs as its server's user is trusted too: it can read the key.

## Out of scope

Multica; Paperclip's own tools for the agent; attachments; a change to the runtime's API.
