# Finance: the payment-control assistant

A bookkeeping firm pays bills for its clients every day. The costly mistakes are paying an account nobody confirmed (a fake "new bank details" email) and
paying an invoice twice. This agent is a control around the payment: it checks payments before money leaves, screens the payment run, and afterwards checks, monitors and traces what actually left the bank.

**The rule:** code computes every number and verdict; the model explains and proposes; a person approves every write. Nothing pays, posts or contacts a vendor.

QuickBooks and Xero already match the easy bank lines and close the month; this agent does neither again. It places a bank line on a bill only to find what a control needs: a payment made twice, short, outside every run or to another account. Data in and out: [FINANCE_DATA.md](FINANCE_DATA.md).

## The control around a payment

| When | Check | Built? |
|---|---|---|
| Before | A vendor's bank-change email holds its unpaid invoices (`skills/mail-vendor-bank-change/`); its statement or invoice question starts its own playbook, which holds nothing (`skills/mail-vendor-question/`) | Yes |
| Before | An invoice entered twice: the later copy is held (`skills/daily-bank-check/`) | Yes |
| Before | Releasing a bank-change hold needs a recorded callback, by a second person, to a number on file before the email (`record_callback`, `rules/callback.py`) | Yes |
| At the run | The batch is screened: held or paid invoice, unknown payee, bad IBAN, changed account (`skills/payment-batch-screen/`) | Yes |
| At the run | The bank file is written with only the payments the screen found clean; a held invoice is never in it (`prepare_payment_run`, `rules/payment_run.py`) | Yes |
| After | The statement must add up to its balances, or it is refused | Yes |
| After | Bank lines matched to invoices: paid, part-paid, paid twice, or left for a person (`skills/daily-bank-check/`) | Yes |
| After | Every payment out traced back to an approved run and to the account the run asked for; one made outside it, or redirected to another account, is caught (`trace_payments`, `rules/run_trace.py`) | Yes |

## Parts

| Part | Where |
|---|---|
| Rules (pure code) | `app/domains/finance/rules/` |
| Ledger and holds | `ports.py`, `store.py`, `postgres-init/39`, `40`, `43`, `45`, `46`, `47`, `48` |
| Read tools | `reconciliation_summary`, `list_exceptions`, `find_duplicate_payments`, `vendor_position`, `screen_payment_batch`, `trace_payments`, `read_mail`, `count_similar_mail`, `search_docs` (the firm's own documents) |
| Investigators | `vendor-change-investigator`, `exception-investigator` (`subagents/`): read-only specialists the playbooks send out in parallel; their figures are held to the same rule |
| The public web (each call waits for a person) | `web_search`, `read_vendor_page` |
| Writes (approved) | `hold_payment`, `release_hold`, `record_callback`, `prepare_payment_run`; `list_pending_actions` reads them, and `get_hold_evidence` reads one invoice's holds as an evidence record (a page and a CSV at `GET /v1/finance/holds/{invoice_id}/evidence`) |
| The overview | `GET /v1/finance/overview` (staff): the open holds and the step each waits at, the last payment run and what it left out, the month's bank lines traced to the runs: one read of what the control recorded and decided (pattern 202) |
| Jobs | `scripts/jobs/finance_jobs.py`: one container (`make finance-jobs-up`) that reads a drop folder in the object store (RustFS in dev), runs the mail watcher and starts the daily check; the jobs it runs: `finance_drop.py`, `finance_daily_check.py`, `mail_watch.py`; `finance_batch_screen.py` for a batch by hand |
| Data in | `make finance-statement`, `make finance-invoices`, `make finance-screen accounts ...`; `make finance-load` (sample, dev only) |
| The demo | `docs/DEMO.md`; `scripts/tools/finance_demo.py` (the demo client's files, and a made-up bank that turns a run into a statement); `tests/domains/finance/test_the_demo_story.py` (the whole story with no model) |

Guards: an answer states only figures a tool returned (pattern 180); the period is code's (187); a statement must foot (191); an invoice file is read only
where nothing is guessed (192); a hold re-derives its claim and a bank-change hold names its email (181).

## Limits

- **Scores:** the sample month and made-up year score 1.00. That guards against regressions; it is not accuracy. `make finance-year` on a client's own year is the real test.
- **Data:** the readers were checked on real files other people published (bank statements and exports, Oracle payables reports, UK public bodies' payment files), and the demo's data uses those layouts with problems added on purpose. No customer's own file has been read yet.
- **Not built yet:** the account a payment went to is checked only where the bank prints it (a CSV export often does not; the tool counts those); "a second person" is the signed-in person of each conversation, not whoever approves (a tool cannot see the approver); the bank file (SEPA `pain.001`, or NACHA for US dollars) has not been uploaded to a bank's portal or checked by a bank; no bank or QuickBooks connection; one client per workspace.
