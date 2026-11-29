# Feature Specification: a platform sign-in that can run turns but cannot approve them

**Feature Branch**: `docs/platform-sign-in` (this design; nothing is built)

**Created**: 2026-11-29

**Status**: Draft, for review before any code

**Input**: two gaps found writing [INTEGRATION.md](../../docs/INTEGRATION.md): the runtime cannot tell a person's approval from one a platform sends with that person's token, and a platform has no machine sign-in of its own.

## Why

An approval is the one thing in this app that must come from a person. Today whoever holds the conversation owner's token can give it, so a platform that was handed a token to *run* turns can also *approve* the writes they ask for. Nothing but the platform's good behaviour prevents it.

## User Scenarios & Testing

### User Story 1 - A platform works for a person and cannot approve for them (Priority: P1)

A person connects a platform to their account. The platform starts turns, reads them, and stops them. When a write waits for approval, the platform can show it but cannot approve it.

**Independent Test**: sign a person in through a platform's own sign-in, run a turn that pauses, and try to approve with that credential.

1. **Given** a credential from a platform's sign-in, **When** it approves a pause, **Then** it is refused, nothing runs, and the pause still waits.
2. **Given** the same credential, **When** it declines the pause or cancels the turn, **Then** that works.
3. **Given** the same credential, **When** the platform asks the sign-in server for the approval permission, **Then** the server refuses to issue it.

### User Story 2 - The person still approves where they always did (Priority: P1)

**Independent Test**: approve the platform's pause from the web page, the CLI and Telegram.

1. **Given** a platform's turn is waiting, **When** the person opens the web page, **Then** it is under "Needs you" and Approve works.
2. **Given** a sign-in from before this change, **When** enforcement is on and the person approves, **Then** they are told to sign in again, and nothing is lost.

### User Story 3 - A platform runs work in its own name (Priority: P2)

A schedule or routine runs as the platform's own account. Its writes wait for a person.

1. **Given** the platform holds only credentials from its own sign-in, **When** its turn pauses, **Then** it cannot approve it.

### Edge Cases

- A deployment in development header mode has no permissions to check: approving stays open there, and the guide says so.
- A person can approve only their own conversations. A pause in the platform's own conversation can be decided only by someone signed in as that account.
- Whoever holds an account's password can sign in through this app's own client and get the approval permission. A platform must never be given a password.

## Requirements

### Functional Requirements

- **FR-001**: Approving a pause MUST require a permission that this app's own sign-in clients offer and a platform's client does not.
- **FR-002**: Declining, cancelling, running and reading MUST need no new permission.
- **FR-003**: A refused approval MUST change nothing and MUST say which permission is missing.
- **FR-004**: Enforcement MUST be off until an operator turns it on; while off, behaviour is as today.
- **FR-005**: The web page, the CLI and Telegram MUST ask for the permission when a person signs in.
- **FR-006**: Registering a platform MUST be one command naming the platform and its return address, and the client it creates MUST offer only the run permission.
- **FR-007**: A token whose tenant cannot be trusted MUST be refused, as today.
- **FR-008**: Refused approvals MUST be counted.
- **FR-009**: The integration guide MUST say what the permission does not protect against.

### Key Entities

- **Platform client**: a sign-in client belonging to one platform and one tenant, able to issue the run permission only.
- **Approval permission**: what a credential needs, beyond running turns, to approve a pending action.

## Success Criteria

- **SC-001**: With enforcement on, no approval made with a platform client's credential ever runs an action.
- **SC-002**: After signing in again, a person approves from each of this app's clients with no new step.
- **SC-003**: An operator registers a platform with one command.
- **SC-004**: With enforcement off, no existing client or test behaves differently.

## Assumptions

- The platform is given tokens, never a password.
- One platform client for each platform and tenant.
- Revoking a person (`authlimit revoke`) already ends every token issued to them, platform tokens included.

## Not included

- Approval by someone other than the conversation's owner (an approver role). [PRODUCTION_REVIEW.md](../../docs/PRODUCTION_REVIEW.md) R12, recording who approved, stays open.
- Machine (client-credentials) tokens: see [plan.md](plan.md) for why.
