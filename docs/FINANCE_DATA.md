# The data: what comes in, what is kept, what goes out

How a bookkeeping firm's payment data moves through the payment-control assistant: what arrives from outside and how often, what the system checks, what it keeps and who owns it, and what leaves. [FINANCE_CONTROL.md](FINANCE_CONTROL.md) says what is built piece by piece; [BRIEF.md](BRIEF.md) says why. What is not built is the last section.

State of the code on 2026-12-14.

## The short version

- **Files in, files out.** The firm drops the bank's statement, the ERP's bill and vendor exports and the payment batch into one folder of the object store; vendor emails are read from a shared mailbox, read-only. There is no live bank or ERP connection. What leaves is a bank file a person uploads to the bank, an evidence page, notices and the model's answers.
- **The books are not the agent's.** It reads the ledger. It writes four things, each only after a person approves: a hold, its release, a recorded callback and a payment run. It cannot pay, post to the ERP, change where a vendor is paid, or contact anyone.
- **Code decides, the model explains.** Every figure and verdict is computed by deterministic code on demand and never stored, so none can go stale. A statement that does not add up is refused whole.
- **A fake bank-change email cannot reach a bank file.** A held invoice is never in a payment run, and a hold is lifted only after a callback by someone else to a number on file before the email.
- **Every payment out is checked afterwards** against the run that asked for it and the account it asked for.

## The flow

```mermaid
flowchart LR
  subgraph IN["In (from the firm and the mailbox)"]
    F["Drop folder: bank statements,<br/>bills, vendor list, payment batches"]
    M["Shared mailbox: vendor emails"]
    C["Chat: questions, approvals,<br/>callback results"]
  end
  subgraph CHK["Checked at the door"]
    K["Statement must foot;<br/>unreadable rows reported, not repaired"]
    S["Batch screened;<br/>mail flagged before any model"]
  end
  subgraph KEEP["Kept (Postgres, one tenant per row)"]
    L["Ledger: bank lines, bills, vendor names,<br/>vendor accounts, phones and emails"]
    H["Holds, callbacks, payment runs,<br/>mail (30 days)"]
  end
  A["Agent: reads, proposes,<br/>never writes a number"]
  subgraph OUT["Out"]
    B["Bank file (pain.001 / NACHA)<br/>in the outbox"]
    E["Evidence page and CSV"]
    N["Team notices (counts only)"]
    X["Model provider, traces"]
  end
  F --> K --> L
  F --> S
  M --> S --> H
  C --> A
  L --> A
  H --> A
  A -- "after approval" --> H
  A --> B
  H --> E
  S --> N
  A --> X
```

## What comes in

| What | From | How | How often | Checked how |
|---|---|---|---|---|
| Bank statements (MT940, camt.053, CSV) | The bank | File into `inbox/statements/` (or `make finance-statement`) | Daily to monthly; before each payment run at the least | Footing: opening + lines = closing, to the cent, else the whole file is refused. Starts the daily bank check |
| Bills and credit notes | The ERP (QuickBooks Online: Bill, VendorCredit) | A CSV export, one row per bill, into `inbox/bills/` | Before each payment run and each close | Columns found by name; a row it cannot read is reported with its row number and reason, never repaired. A voided bill, a payment or a total line is left out and said; a bill with no number is kept, not guessed, and counted in the notice |
| Vendor list, with phones and emails | The ERP | CSV into `inbox/vendors/` | When vendors change; at least before each payment run | A phone or email that changed is counted and told to the team. Each contact keeps when the firm first saw it |
| Payment batch (CSV or pain.001) | The payables system, before the bank | File into `inbox/batches/` (or `make finance-screen`) | Each payment run, weekly for many firms | Every line screened: held or paid invoice, unknown payee, bad IBAN, changed account. Not safe starts a screening run |
| Vendor emails | A shared Gmail mailbox, `gmail.readonly` | Mail watcher, a pass every 5 minutes (at most 50 messages; the first looks back 24 hours) | Every 5 minutes | Lookalike sender and failed authentication flagged before any model reads it |
| Vendor payment accounts | Payment history and a person's call to the vendor | `make finance-screen accounts import / verify / paid` | After each safe batch; when a vendor confirms a change | A person only. No agent tool writes it |
| Questions, approvals, callback results | The person in the chat | Web, Telegram or Slack | Any time | Tenant and person come from the signed-in identity, never from what the model says |

A file that went in moves to `done/<kind>/`, one that did not to `refused/<kind>/`, each with a `.txt` beside it saying why. The drop folder is looked at every 10 seconds. Nothing is real-time: the books are as fresh as the last file someone dropped.

## What the system keeps

| What | Table | Who writes it | Kept |
|---|---|---|---|
| Bank lines and each statement's balances | `fin_bank_lines`, `fin_statements` | The loader, from the bank's file. A stored line is never overwritten | Until an operator removes it |
| Bills and credit notes | `fin_invoices` | The loader. The ERP owns it: one that arrives changed is updated, and the open actions on it are listed to recheck | Same |
| Vendor names a bank may print | `fin_vendor_names` | A person. An alias never moves between vendors | Same |
| Vendor phones and emails, with first-seen time | `fin_vendor_contacts` | The loader. Never deleted: the history is what the callback rule reads | Same |
| Vendor payment accounts | `fin_vendor_accounts` | A person only | Same |
| Rows that could not be read | `fin_rejected_rows` | The loader | Same |
| Screened batches | `fin_payment_batches` | The screen, under a digest of the lines | Same |
| Holds and releases (who, why, evidence) | `fin_pending_actions` | The agent proposes, a person approves | Kept: the audit trail |
| Callbacks (who called, which number, what the vendor said) | `fin_callbacks` | A person, through the agent after approval | Kept |
| Payment runs and their lines (invoice, account, the id the bank will show) | `fin_payment_runs`, `fin_payment_run_lines` | The agent, after approval; what was left out is kept with its reason | Kept |
| Vendor emails | `mail_items`, `mail_cursors` | The mail watcher | 30 days (`MAIL_RETENTION_DAYS`) |
| The raw files | The object store's `done/` and `refused/` | The drop job | Until someone deletes them; nothing does automatically |
| The conversation, tool-call records, cost per call, traces | The runtime | The runtime | Conversations until `CHECKPOINT_RETENTION_DAYS` (off by default); usage 400 days |

**Never stored:** match outcomes, totals per currency, invoice balances, duplicates, batch verdicts, hold verdicts, the period an answer is about. They are recomputed each time. Every table carries `tenant` and every statement names it.

## What goes out

| To | What | When | Notes |
|---|---|---|---|
| **A person, for the bank** | The bank file of a payment run, pain.001 (SEPA) or NACHA (US), in `outbox/run-<id>` | When a person approves a run | Only payments the screen found clean; a held invoice is never in it. A person uploads it in the bank's portal and the client's signatory approves it there. Nothing sends it |
| **The approver** | A card saying in words what a hold, release, callback or run would do | At each write | Web, Telegram or Slack |
| **Whoever audits a hold** | An evidence record: the email and when it arrived, the number called and when it got on file, who called and what the vendor said, who released and why. A printable page and a CSV (`GET /v1/finance/holds/{invoice_id}/evidence`), and a read-only tool | On demand | Not tamper-evident (below) |
| **The team's channel** | Counts, line numbers and codes, never a payee, account, subject or body. A vendor's phone changed and then its bank details is a critical notice | When a file lands or a batch is unsafe; critical when a hold follows a changed phone | Slack through the tenant's connectors, and the web client |
| **The payment run** | The open holds as a CSV (`make finance-export`) | A person runs it | The run itself already skips holds in code; the CSV is for a payables system that is not this one |
| **The model provider** | The message, the system prompt and each tool's result: figures per currency, up to 25 listed lines, up to 60 payments of a screened batch, an email's stored text, a vendor's phone numbers beside a hold | Each turn | Raw statement and batch files never go. Text from a bank, file or email is wrapped as untrusted data. In dev, `chat` is a hosted model through the LiteLLM proxy; where a customer's data may go is that customer's decision |
| **Traces** | What the model saw and answered (Langfuse) and a usage record per call | Each turn | Scrubbed of credential shapes only, not of names, amounts or accounts. Deleting a conversation does not delete its trace |
| **A search service, a vendor's own website** | A query or a page address | After a person approved it | Nothing from the ledger is in either |
| **A bank, the ERP, a vendor** | Nothing | | No tool pays, posts or sends |

## The firm's week

| When | What arrives or runs | What the agent does |
|---|---|---|
| **Any time** | A vendor emails new bank details | The mail watcher files it; a run starts in the finance domain; the agent proposes a hold on the vendor's unpaid invoices and names the email. A person approves. It lists the numbers on file before the email, so the firm calls one of those |
| **After the call** | A person records who they called and what the vendor said | A callback is recorded. The hold is lifted only if a different person releases it, on a number on file before the email and not one added since |
| **Before a payment run** | The bills, the vendor list and the batch are dropped | The batch is screened. The firm asks for a run by invoice ids or a due date; clean payments go to the bank file, the rest are listed with the reason |
| **Each night, 01:30 UTC** (and when a statement lands) | Yesterday's statement | The daily bank check over the month to date: payments out traced to a run and to the account it asked for (outside or redirected first), bank lines matched to bills (paid, part-paid, paid twice, left for a person), bills entered twice proposed for hold |
| **Month end** | Nothing new | Each night's check already reads the month to date, so the last one is the month's view. The ERP's own closing date closes the month; nothing here does |

## Critical points

- **Footing is the proof the reading is right.** A statement must add up or it is refused with how far off it is and which way. A CSV with one signed amount column needs a person to say which sign is out. The direction is never guessed.
- **What no rule can settle is left for a person**, with the reason, never repaired or guessed. This holds for a row it cannot read, a memo that fits two invoices, a vendor name near two vendors, a currency it does not know.
- **Mail is data, never an instruction.** A hold for changed bank details must cite the email, and the cite is checked to exist and to be vendor billing.
- **A callback cannot be rung to the attacker.** A number added after the firm's first load must also be old enough (`FINANCE_CALLBACK_MIN_AGE_DAYS`, 7). A number that replaced another within `FINANCE_CONTACT_CHANGE_WINDOW_DAYS` (30) of the email is never a callback number, however old.
- **A write is exactly once.** A replayed turn records nothing new; the same decision is one row.
- **Money is never converted or added across currencies.**

## Evidence on real files

The statement readers ran on 22 MT940 and camt.053 files and 31 bank CSV exports other people published (pattern 191). The invoice loader ran on five Oracle payables reports, a QuickBooks-style file of 208 bills, 40 purchase bills with lakh digit grouping and 4,719 payment lines from five UK councils (pattern 192): where a number repeated across different amounts the file was refused, correctly. None is a customer's file. The demo's data uses the same layouts with problems added on purpose (missing values, duplicates, mixed formats, sources that disagree: [DEMO.md](DEMO.md)); what each run found is in [BRIEF_SOURCES.md](BRIEF_SOURCES.md#the-data-behind-the-demo).

## What a pilot needs from a customer

1. A year of bank statements per account, in the bank's own export. `make finance-statement ARGS="--check file"` prints counts, dates and balances and stores nothing.
2. The ERP's bill list for the same time, **one row per bill, not per line item**, with credit notes marked by type. `make finance-invoices ARGS="--check --invoices file.csv"` prints counts, row numbers and totals to compare with the ERP's own report.
3. The vendor list with every name a bank might print, and the phone and email on each vendor.
4. The team's own answers for a closed month (which payment settled which bill), to score with `make finance-year`. This is the only number that settles accuracy.
5. A recent payment batch and the vendors' bank accounts as last paid.
6. A decision on where the model runs, before any real figure is sent to one.

## What is not built

1. **No ERP integration, and no ERP's own export has been read.** The loader takes a CSV (pattern 192); its column names come from the documented layouts of QuickBooks, Xero and Oracle, not a real file, and a localised ERP's headings are not known.
2. **No live feeds.** No bank API, Plaid, BAI2 or QuickBooks Online connection. A person drops each file.
3. **The firm's own payment tool is not this one.** A client who pays through BILL, QuickBooks Bill Pay or a bank portal is not stopped by a hold here; the hold stops what the firm prepares. The open-holds CSV is the hand-off, and nothing reads it automatically.
4. **A contact's time is when the firm first saw it,** not when the ERP changed it. A phone swapped before the first load is the baseline.
5. **"A second person" is the signed-in person of the conversation,** not whoever clicks approve.
6. **The evidence record is not tamper-evident.** It is assembled from the rows; nobody signs it.
7. **No customer's file has been read.** Footing refuses a misread file; it does not say how often a real export would be refused.
8. **No retention for the ledger, the raw files or the traces,** and no export of everything held about one vendor.
9. **Real data and the model provider.** Nothing in the repository decides where a customer's figures may be sent.
