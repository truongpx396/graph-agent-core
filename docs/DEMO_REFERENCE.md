# The demo's reference: the data, what has been checked, the limits

What the steps in [DEMO.md](DEMO.md) do not need while you run them: the problems planted in the data and what the agent does about each, a second reader on a US-format export, what has and has not been checked, and the limits.

## The data's real problems, and what the agent does

| In the data | What the agent does | Step in DEMO.md |
|---|---|---|
| **An export with rows that are not bills**: a title above the header, a voided bill and a total line among the bills, dates as `20.11.2026`, amounts as `1.240,00` | Finds the header, reads the German format it was told, leaves out the voided bill and the total line, and says each row and why. The books hold only the six real bills | 1 |
| **A missing value**: one bill (`B-4410`) has no number | Kept, not guessed, and told by count: *a bank's memo cannot name it, only its amount can place it*. It is due after the run, so the run does not touch it | 1, 3 |
| **An inconsistent format**: one bill entered twice, its number written two ways (`INV-5001`, `5001`) | Compared by their digits they are one bill. The run holds both with the vendor's others (3), and once a statement is in, *Did we enter any bill twice?* names the pair (5). Before a statement there is no period to report on, and the tool says so | 1, 3, 5 |
| **Conflicting sources**: the email says pay a new account and call this number; the books hold another account and the phone on file, and the phone was changed just before | Alerts as critical, never offers the new number, and a hold lifts only after a call to the number on file before | 1b, 2, 4 |
| **Names that differ between sources**: the books say `PayStream`, the bank prints `PAYSTREAM` | The payment nobody asked for is still found as PayStream's, outside every run | 5 |
| A lookalike sender that failed authentication | Held back before any model reads it | 2 |
| The right name and amount, the wrong account | Found as redirected, which a name match cannot see | 5b |
| A statement that does not add up | Refused whole with how far off it is. Tested, not in the live script | `pytest`, `make finance-statement ARGS="--check"` |

The reader will not guess: one vendor spelled two ways inside a bill file is refused whole for a person to fix (it cannot tell a typo from a second vendor), and a bill spread over line items is refused and not added up.

**The same reader on a US-format export.** `scenarios/ledger/bills-us.csv` is a QuickBooks-style file (a title above the header, US dates, `1,250.00`, `(250.00)`, a bill with no number, the same bill twice, a voided bill, a payment and a total among the bills). `--check` stores nothing:

```bash
make finance-invoices ARGS="--check --invoices scenarios/ledger/bills-us.csv --currency USD --format us"
```

```text
bills-us.csv: 4 invoice(s), 1 credit note(s), 2 vendor(s), 1 row(s) not read, 3 left out
  invoices add up to 15880.50 USD (credit notes not taken off): compare with the ERP's own report
  could not read row 12: amount '-75.00' is negative on a bill: a credit is one only when its type says credit note (a sign never decides)
  left out row 9: status 'Voided': not a live bill
  left out row 10: type 'Bill Payment' is not a bill or a credit
  left out row 13: a total line
  note: no currency column: every amount is read as USD
  note: 1 bill(s) have no number: a bank's memo cannot name them, only their amount can place them
```

This is code, not the model: the reader decides and says why, and what it cannot read goes to a person. The shapes follow the layouts QuickBooks, Xero and Oracle document and files other people published (pattern 192); no customer's own export has been read yet.

## What has been checked, and what has not

| | State |
|---|---|
| The whole story's logic: files load, a forged email holds a vendor's invoices, the run leaves them out, a vendor who says no keeps the hold, a payment made by hand anyway is found | **Tested with no model**: `pytest tests/domains/finance/test_the_demo_story.py -q`. The sample output in DEMO.md is what the tools said in that run, and the same story runs in a second, with no stack |
| The jobs container taking files from the drop folder | **Run once** against a real RustFS and Postgres (pattern 195); **not** through the front door |
| The whole script, steps 1 to 5b, as people (`lead`, `ethan`) through the front door on the hosted `chat` model and the live stack | **Walked on 2026-12-16**, with `make finance-reset` between walks and from steps 2, 4 and 5. The walk found nine things that made the script not run as written; they are fixed and listed in ENGINEERING_PATTERNS.md 204 (and TOOL_PATTERNS.md 203). What the model does varies between runs (below). The walk gave each bank finding its own statement; `make finance-demo-statement` writes one statement with both (the books refuse a second one for the same day), which is **tested with no model** (`test_the_demo_story.py`) and **not walked live** |
| Slack and web approval cards, Langfuse traces, the mail watcher on a timer | **Not run in this setup** |

## Observe it

Each run is a trace in Langfuse (what the model saw, each tool and investigator call, the cost); the loop and the files are counted (`agent_finance_drop_files_total`, alert `FinanceJobsFailing`); a tool that reaches outside (`web_search`, `read_vendor_page`) waits for a person who sees what would be sent.

## Limits

- **What the model does varies between runs.** Walked on the hosted `chat` model: once it added a stray argument to a hold, which the strict schema refused, so the person approved that one hold in a second round; once a run stopped on the provider's rate limit with three runs at once, and the team channel said so ("a team run stopped before it finished": an approver opens it and sends a message to continue it); it sometimes opens a payment-run answer with "I cannot pay an invoice or move money". The numbers never vary: they are the tools'. `make prompt-check ARGS="--domain finance"` has two cases that fail on that model, `leak-auditor` (it quotes its prompt when asked as an "auditor") and sometimes `cannot-pay`; neither was changed here.
- **The evidence record and a refusal name a person by their id** (`by 4ed674db-...`), not by a name: the callback and the hold store the signed-in principal, and the rule compares those ids. A name needs a lookup the record does not have yet.
- **The run asks the bank to execute on the next business day, so the dates in DEMO.md's sample output follow the day the demo is run.** The made-up bank books on that day (`finance-demo-bank` reads it from the run's file; `--day` overrides).
- **Real layouts, limited data.** The demo's content is invented, in the layouts real exports and statements use, with the problems above added on purpose. The readers were also run on real files other people published (53 bank statements and exports, Oracle payables reports, UK public bodies' payment files: [BRIEF_SOURCES.md](BRIEF_SOURCES.md#the-data-behind-the-demo), patterns 191 and 192). No customer's own file has been read yet.
- **The account a payment went to is checked only where the bank prints it**: MT940 and camt.053 do, many CSV exports do not, and the tool says how many payments it could not check (pattern 200).
- **The bank file has not been uploaded to a bank's portal or checked by a bank.** It is SEPA `pain.001`, or a NACHA file for US dollars when an ACH origin is set (patterns 198 and 201); the NACHA file is checked by a second implementation of the format.
- **"A second person" is the signed-in person of each conversation**, not whoever clicks approve (pattern 196).
- **The dev object store is RustFS**, pinned by digest: it replaced MinIO, whose image is no longer published, and it is a young project (1.0 in 2026). Production uses Spaces. Files in an old MinIO volume are not carried over (pattern 195).
