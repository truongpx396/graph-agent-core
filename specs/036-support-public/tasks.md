---
description: "support-public and knowledge by domain: the work as it was done"
---

# Tasks: `support-public` and the Knowledge Each Domain May Read

**Reading this file**: reconstructed 2026-12-27 from PRs #378 and #379; the feature had no task list. `[X]` is built, with where it is; `[ ]` is a gap the spec disclosed and that is still open.

- [X] T001 Constitution 5.1.0 and ACCESS_PATTERNS.md 171, 172
- [X] T002 [US1] The tag on a document, its index and the scope in the pre-filter: `app/core/knowledge_scope.py`
- [X] T003 [US1] The scope bound to the search, the pre-fetch and a specialist
- [X] T004 [US3] The audience rule when the graph is built: `app/agent/graph/audience.py`
- [X] T005 [US3] Who may open a domain: `app/core/domain_access.py`
- [X] T006 [US2] The domain, its prompt, skill and tools: `app/domains/support/{public,public_tools}.py`, `app/domains/support-public/`
- [X] T007 The contract, the deploy settings and the web client's suggestions
- [X] T008 Behaviour cases: `scripts/checks/prompt_behaviour.yaml`
- [ ] T009 Judge the prompt: `make prompt-check`, and a DeepEval suite
- [ ] T010 **HUMAN** A customer's first sign-in through the real front door
- [ ] T011 A publisher role apart from the editor
- [ ] T012 Change a tag without uploading again; `domains` in the web client's upload form
- [ ] T013 A web client for customers only
