# Specification Quality Checklist: A Runtime Contract an Agent Platform Can Drive

**Created**: 2026-11-28 · **Feature**: [spec.md](../spec.md)

## Content Quality

- [x] Focused on user value
- [x] All mandatory sections completed
- [ ] No implementation details (see notes)

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable and technology-agnostic
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] Functional requirements have clear acceptance criteria
- [x] User scenarios cover the primary flows

## Notes

- The one unchecked item is deliberate: the feature IS an API contract, so event types, error codes and two routes are the requirements, not their implementation.
- The two decisions that needed the owner (how to version a breaking union, how far to go before review) were taken on 2026-11-28 and are in [plan.md](../plan.md).

## Part 2: trusted platforms (026)

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-11-29

### Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

### Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

### Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

### Notes

- The technical design and the decisions taken are in [plan.md](../plan.md), not in the spec.
- The spec names `unattended`, the one request flag a platform must use, as earlier specs in this repository name the API a reader needs.

## Part 3: the Paperclip adapter (027)

*(Checked after the fact, 2026-12-27: 027 was written without a checklist.)*

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable, and each is held by the adapter's own tests ([quickstart.md](../quickstart.md))
- [x] Scope is clearly bounded; dependencies and assumptions identified
- [ ] Success criteria are measurable as written: they are stated without numbers or ids
- [ ] Verified against the real system: no Paperclip server has run it
