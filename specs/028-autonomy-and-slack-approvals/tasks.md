---
description: "Autonomous mode, connectors and Slack approvals: the work as it was done"
---

# Tasks: Autonomous Mode, Slack Notices and Approving from Slack

**Reading this file**: reconstructed 2026-12-27 from PRs #338, #353 and #358; none of the three had a task list. `[X]` is built, with where it is; `[ ]` is a gap the spec disclosed and that is still open. Ids are new.

## Part 1: autonomous mode (028, #338)

- [X] T001 [US1] The policy and its state: `app/agent/graph/autonomy.py`
- [X] T002 [US1] The gate reads the decision: `app/agent/graph/hitl.py`
- [X] T003 [US2] The tools a domain lists, and a build that refuses another tier: `AgentManifest.auto_approvable`
- [X] T004 [US3] The flag on one message, through the job to the attended path only
- [X] T005 [US1] The switch, the mark on the message and on the step: `web/src/features/chat/`
- [X] T006 The metric, the alert, constitution 3.0.0, GRAPH_PATTERNS.md 134
- [ ] T007 The CLI and Telegram cannot ask for it
- [ ] T008 No permission for one person or one tenant

## Part 2: connectors (029, #353)

- [X] 029-T001 [US029-1] The table, the store and the rules: `postgres-init/29-notification-connectors.sql`, `app/agent/runtime/connectors.py`
- [X] 029-T002 [US029-1] The API and the page: `/v1/connectors`, `web/src/features/connectors/`
- [X] 029-T003 [US029-2] Delivery beside the team channel: `app/adapters/outbound/notify/team_channel.py`
- [X] 029-T004 [US029-3] Slack's address only, no redirect; another tenant's id is absent
- [ ] 029-T005 An integration test against a real Postgres
- [ ] 029-T006 The credential encrypted at rest
- [ ] 029-T007 **HUMAN** A run against a real Slack workspace

## Part 3: approving from Slack (030, #358)

- [X] 030-T001 [US030-1] The signed listener and the link pages: `app/adapters/inbound/channels/slack/{signature,server,link}.py`
- [X] 030-T002 [US030-2] The hint, from the worker to the bot: `app/ports/outbound/approval_hints.py`, `app/platform/approval_hints.py`
- [X] 030-T003 [US030-3] `/agent approvals`
- [X] 030-T004 [US030-4] The record, the claim and the click: `slack/{approvals,bot}.py`
- [X] 030-T005 One wording of a pause for both channels: `app/adapters/inbound/channels/approval_text.py`
- [X] 030-T006 The front door's routes, `make slack-up`, the dev and prod services, two alerts, CHANNEL_PATTERNS.md 139
- [ ] 030-T007 **HUMAN** Run it against a real workspace; check first how a button click is signed
- [ ] 030-T008 More than one workspace or tenant per process
- [ ] 030-T009 Socket Mode, for a deployment with no public address
