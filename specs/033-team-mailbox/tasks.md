---
description: "The team mailbox, its scenarios and notices, and the playbook board: the work as it was done"
---

# Tasks: The Team Mailbox, Its Scenarios and Notices, and the Playbook Board

**Reading this file**: reconstructed 2026-12-27 from the merged pull requests; none of the three specs had a task list. `[X]` is built, with where it is; `[ ]` is a gap the specs disclosed and that is still open. Ids are new.

## The mailbox (033, #361 to #363)

- [X] T001 [US1] The ports and the tables: `app/ports/outbound/mail.py`, `postgres-init/32-mail-items.sql`
- [X] T002 [US1] The Gmail source, read-only: `app/adapters/outbound/gmail/`
- [X] T003 [US2] The checks, the classifier and the router: `app/mailbox/{checks,classify,routing}.py`
- [X] T004 [US1] [US4] The pass and its job: `app/mailbox/watch.py`, `scripts/jobs/mail_watch.py`
- [X] T005 [US3] `read_mail`, `count_similar_mail` and three playbooks
- [X] T006 [US3] The mail tools only for the runner and approvers; the ticket lookup of the complaint playbook
- [X] T007 The weekly review: `app/domains/ops/mail_review.py`, `scripts/jobs/mail_weekly_review.py`, the reply mark
- [ ] T008 **HUMAN** A real Gmail account
- [ ] T009 The classifier's accuracy, and the label set compared with it
- [ ] T010 A second real model on the playbooks

## Scenarios, the demo and notices (034, #364 to #369, #377, #380, #383, #384)

- [X] 034-T001 [US034-1] The catalog and its replay (Part 1): `scenarios/mail/`, `tests/mailbox/test_scenario_catalog.py`
- [X] 034-T002 The gaps it found (Part 2), with incidents for each tenant
- [X] 034-T003 [US034-1] Mailpit, the personas and the demo commands (Part 3): `scripts/tools/mail_demo.py`
- [X] 034-T004 [US034-2] Notices, tags and the conversation's address (Part 4): `postgres-init/36-team-notices.sql`
- [X] 034-T005 [US034-2] A stopped run says so; the header's pages (Part 5)
- [X] 034-T006 [US034-3] The playbook by name, the live turn, the steps (Part 6)
- [X] 034-T007 [US034-3] The open trail and the mail on the card (Part 7), in the lists (Part 8), the trace (Part 9)
- [ ] 034-T008 One run for a conversation of mails, not one for each message
- [ ] 034-T009 The guard's windows measured on the real ML service
- [ ] 034-T010 **HUMAN** Look at the pages in a browser

## The board, the gate and the guard (037, #382)

- [X] 037-T001 [US037-2] The board for each tool, with `when`
- [X] 037-T002 [US037-1] `record_verdict` and the gate: `app/domains/ops/verdict.py`, `app/agent/graph/playbook_gates.py`
- [X] 037-T003 [US037-1] The claim guard: `ToolDisplay.claims`
- [X] 037-T004 `calls` in a scenario, checked by the demo; the playbook's wording
- [ ] 037-T005 The verdict on the approval card
- [ ] 037-T006 Gates for the lead and complaint playbooks
- [ ] 037-T007 A live run of the incident playbook with a real model since its wording changed
