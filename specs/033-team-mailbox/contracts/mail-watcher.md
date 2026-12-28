# Contract: The Mail Watcher

**Feature**: [../spec.md](../spec.md) | **Data model**: [../data-model.md](../data-model.md)

**Status**: Retrospective. Code: `app/mailbox/`, `app/ports/outbound/mail.py`, `scripts/jobs/mail_watch.py`. Tests: `tests/mailbox/`, `tests/scripts/jobs/test_mail_watch.py`, `tests/adapters/outbound/gmail/`,
`tests/integration/test_mailbox_real_postgres.py`. Reasoning: [`RUNTIME_PATTERNS.md`](../../../docs/RUNTIME_PATTERNS.md) 147.

## The job

`make mail-watch` runs one pass and exits 0 (done), 1 or 2 (it could not do its work). It is safe to run again at any time.

`MAIL_ROUTES` is `category=domain:playbook`, separated by commas. A playbook must be a skill of its domain.

## What leaves the pass

| To | What |
|---|---|
| the API | one `POST /v1/system-runs` for each routed message: playbook, message id, labels; never text of the mail ([the contract](../../031-team-conversations/contracts/system-runs.md)) |
| the team channel | one digest with counts, and one line for each held-back message: flags, the sender's cleaned domain, the reference |
| logs and metrics | ids and outcomes |

## The agent's side

`read_mail(ref)` and `count_similar_mail(ref)`: read-only, for the runner and the domain's approvers, framed as untrusted. In ops also `mail_week_overview`, `list_repeat_senders` and `mail_sender_history`.

## Invariants a change must preserve

| # | Invariant | Held by |
|---|---|---|
| 1 | The source cannot send, label or delete | the port has no such method; `tests/adapters/outbound/gmail/` |
| 2 | A hostile message starts nothing, whatever the model says | `tests/mailbox/test_routing.py`, `test_watch.py` |
| 3 | A message is decided once | `test_watch.py`, `test_mailbox_real_postgres.py` |
| 4 | A sender's text reaches the model only through `read_mail`, and the team channel never | `test_watch.py`, `tests/domains/shared/test_mail_tools.py`, `tests/mailbox/test_scenario_catalog.py` |
| 5 | A classification can lower autonomy and never raise it | `test_routing.py` |
| 6 | A refused sign-in is not retried in the run | `test_mail_watch.py` |
| 7 | Another tenant's reference reads as absent | `test_mail_tools.py`, `test_mailbox_real_postgres.py` |
