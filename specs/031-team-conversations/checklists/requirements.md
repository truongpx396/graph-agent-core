# Specification Quality Checklist: Team Conversations, System Runs and Turn Hints

**Purpose**: Check the specification after the fact; it was written without one
**Created**: 2026-12-27 (retrospective)
**Feature**: [spec.md](../spec.md)

## Content Quality

- [ ] No implementation details (languages, frameworks, APIs): the rule is written with its settings and claim names
- [x] Focused on user value and business needs
- [ ] Written for non-technical stakeholders: "Why" and the scenarios are; the rest is written for operators and reviewers
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have a named test ([quickstart.md](../quickstart.md))
- [x] User scenarios cover primary flows
- [x] Feature meets the measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- An open box is a fact about a merged document, not work to do.
- The requirements of 031 and 032 are the original ones; those of 035, and all success criteria, were written afterwards.
- Principle II was amended twice here (4.0.0, 5.0.0).
- The 035 spec's own "Part 2" is the web client half of turn hints, not system runs.
