# Feature Specification: trusted platforms, for systems with their own users

**Feature Branch**: designed on `docs/platform-sign-in`, built on `feat/trusted-platforms`

**Created**: 2026-11-29, rewritten 2026-11-30

**Status**: Built 2026-11-30. The exact rules: [contracts/platform-token.md](contracts/platform-token.md)

**Input**: "when integration with other platform, the traffic would go directly to agent's apis (with knowned tenant/users)"; "the platforms have its own users"; "let it to be able to approve too by default too as it operates on its own tenant/user data any way"

## Why

Today every caller needs an account on this deployment's sign-in server. A platform with its own users cannot use the agent without creating an account for each of them here.

Letting it call the API and state a tenant and user in headers would let anyone who can reach the API be anyone. Instead, an operator **registers** the platform once; the platform then signs for its own users, and the front door checks the signature.

## User Scenarios & Testing

### User Story 1 - A platform's user needs no account here (Priority: P1)

**Independent Test**: register a platform with a test key and run a turn for a user this deployment has never seen.

1. **Given** a registered platform, **When** it sends a request signed for one of its users, **Then** the turn runs as that tenant and user of that platform.
2. **Given** a request that is unsigned, signed with another key, expired, or naming a tenant the platform was not registered for, **Then** it is refused and nothing runs.

### User Story 2 - The platform's user approves in the platform (Priority: P1)

1. **Given** a paused turn, **When** the platform sends the user's answer, **Then** it is applied: approval is allowed by default.
2. **Given** a platform registered with approval switched off, **When** it answers a pause, **Then** it is refused; it can still cancel.

### User Story 3 - A platform reaches only its own data (Priority: P1)

1. **Given** two platforms and the deployment's own tenants, **When** one platform sends any request, **Then** it can never read or change what belongs to another or to the deployment's own people, even if the names are the same.
2. **Given** a domain the platform was not given, **When** it names it, **Then** it is refused.

### User Story 4 - The operator stays in control (Priority: P2)

1. **Given** a registered platform, **When** the operator removes it, **Then** every request it signs is refused.
2. **Given** a platform sending too much, **Then** it is limited as a whole, and for each of its tenants and users.
3. **Given** one of its users is blocked, **Then** that user is refused however recently the platform signed for them.

### Edge Cases

- The same user id on two platforms, or on a platform and here, is two different people.
- A platform's users cannot sign in to this web page: their approvals come only through the platform.
- A platform with nobody to ask (a schedule, a routine) must ask for `unattended`, which declines.
- A platform replaces its key.

## Requirements

### Functional Requirements

- **FR-001**: The front door MUST accept a request carrying a short-lived (at most 5 minutes) token signed by a registered platform and addressed to this deployment.
- **FR-002**: The tenant MUST be one the registration lists. Tenant and user MUST be marked with the platform's name, so they can never equal a native one or another platform's.
- **FR-003**: Platform traffic MUST pass the front door like any other. The API MUST NOT accept a caller's own statement of who it is.
- **FR-004**: A platform MUST be able to approve and decline by default. A registration MAY switch this off.
- **FR-005**: A platform MUST reach only the domains its registration lists. The operations domain is not among the defaults.
- **FR-006**: Rate limits MUST apply for each of its tenants and users, and for the platform as a whole. Spend limits apply for each tenant.
- **FR-007**: Removing a registration MUST end the platform's access. An operator MUST be able to block one of its users until unblocking them.
- **FR-008**: Every approval answer MUST be recorded with the tenant and user, which name the platform.
- **FR-009**: With no platform registered, behaviour MUST be unchanged.
- **FR-010**: The integration guide MUST say what a platform promises: a person made every approval it sends.

### Key Entities

- **Platform registration**: name, public key, tenants, domains, whether it may approve, limits.
- **Platform token**: who the platform says is calling: tenant, user, when it expires.

## Success Criteria

- **SC-001**: A platform's first turn needs one registration and no account created here.
- **SC-002**: No request a platform signs is ever served as a tenant it was not registered for.
- **SC-003**: A removed platform is refused after one restart of the front door.
- **SC-004**: With no registration, every existing test passes unchanged.

## Assumptions

- A platform can keep a private key and sign tokens with it.
- The operator trusts a platform it registers to ask a person before approving.
- A platform's tenants are new and empty here: they see none of the deployment's data.

## Not included

- Platforms acting for people who already have accounts here ([plan.md](plan.md), "Later").
- Letting a platform work inside one of the deployment's own tenants.
- A way for a platform's users to sign in to this web page.
