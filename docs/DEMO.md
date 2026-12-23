# Demo: the agent working across the books, the vendor's email and the bank

Three selling points, each shown by an event you cause with one command or one message; the agent does the rest.

1. **It stops the wrong-account payment and keeps the proof** (steps 1b to 4b). A vendor's "new bank account" email starts the agent on its own: it holds the vendor's bills and lists the numbers on file *before* the email to call. A release is refused until a call is recorded and a second person lifts it, and the record is one page for the managing partner or an insurer.
2. **It does payment day across the books** (step 3). It screens every payment, writes one bank file with only the clean ones and says why each other bill was left out.
3. **It watches what actually left the bank and gives the bookkeeper one daily list** (steps 5 and 5b). It finds a payment no run asked for and one sent to another account, then answers *Give me today's worklist*.

The customer and the problem are in [BRIEF.md](BRIEF.md); what is built is in [FINANCE_CONTROL.md](FINANCE_CONTROL.md). A *payment run* (step 3) is a batch of payments that becomes one bank file, which a person asks for. A run that "starts on its own" (steps 2 and 5) is an agent session an event started: it reads and proposes, and pays nothing.

## Before you start

The setup is the README's [Quickstart](../README.md#-quickstart-and-demo); it ends with the books loaded (`make finance-reset`). Sign in at https://api.localhost:8443/ and open *Finance / Payment control*:

- **`ethan`** asks, and approves what the agent proposes in their own chat.
- **`lead`** answers the team's runs (step 2) and is the second person for a release (step 4).

Keep the team channel (its notices say what each event did) and the RustFS console (http://localhost:9001/rustfs/console/, bucket `ingest-uploads`, keys in `.env.example`) at hand. **To redo any step, run `make finance-reset`** ([Start over](#start-over)).

## The run, about ten minutes

Each step is something to copy: a command in a terminal, or a message to paste into the chat as the person named. Under it, **For** says what it shows and **Expect** what you should see. The dates follow the day you run the demo.

### 1. The books are loaded (before the demo)

Nothing to run if the README's step 6 ran. To load them again (or to start over from any step):

```bash
make finance-reset
```

- **For:** the demo client's books, shaped like a real export: a title above the header, `20.11.2026`, `1.240,00`, a voided bill and a total line among the bills. The planted problems are in [DEMO_REFERENCE.md](DEMO_REFERENCE.md#the-datas-real-problems-and-what-the-agent-does).
- **Expect** in the team channel, within ten seconds: *Vendor list vendors.csv: 3 vendor(s), 6 phone or email added.* and *Bill file bills.csv: 6 invoice(s) and 0 credit note(s) read, 6 new, 0 already on file, 0 changed; 2 row(s) left out because they are not live bills (a void bill, a payment, a total line); 1 bill(s) have no number, so a bank's memo cannot name them and only their amount can place them.* Each file moves to `done/` with a note beside it that lists every left-out row and why.

### 1b. A phone is swapped, the fraud's first move · 30 s

```bash
make finance-demo-swap
```

- **For:** PayStream's phone is changed in the books just before the forged email, as an attacker would.
- **Expect:** a **critical** notice, *1 vendor(s) now have a different phone or email than before*; the note beside the file names PayStream.

### 2. An email arrives · 2 min

```bash
make mail-demo SCENARIO=13
```

Then sign in as `lead`, open the run the email started and approve the three holds.

- **For:** PayStream's "our remittance account is changing" email, sent with three more: its statement question, a second bank change with a reply address elsewhere, and a lookalike.
- **Expect:** the lookalike is held back before any model reads it. A run starts on its own for the other three, each with the playbook for its kind (the two bank changes `mail-vendor-bank-change`, the statement question `mail-vendor-question`, which holds nothing). For PayStream's new account the playbook sends the `vendor-change-investigator` out beside its own lookups: it reads the email's checks, the firm's payment policy and the insurer's condition. The agent proposes a hold on each of PayStream's three unpaid bills, naming the email. After step 1b, each hold ends *ALERT: CONTACT CHANGED BEFORE THIS BANK CHANGE*, the team is told again, and the new number is never offered to call.

```text
3 open pending action(s):
- #1 hold_payment: invoice B-5001, 1,240.00 EUR, bank_details_changed (mail:VB-1)
    callback numbers (on file before the email): +442079460100 (first load); no callback recorded
- #2 hold_payment: invoice B-5002, 860.50 EUR, bank_details_changed (mail:VB-1)
    callback numbers (on file before the email): +442079460100 (first load); no callback recorded
- #3 hold_payment: invoice B-5003, 1,240.00 EUR, bank_details_changed (mail:VB-1)
    callback numbers (on file before the email): +442079460100 (first load); no callback recorded
```

### 3. Payment day · 2 min

As `ethan`, paste this into the chat and approve:

```text
Prepare the payment run for everything due by 15 December.
```

- **For:** the run screens every payment against the books, the holds and the accounts.
- **Expect:** a bank file with only Hollis Freight and Marlowe Print, and every other bill left out with its reason. The answer is the tool's:

```text
Prepared payment run 921f66a575f2: 2 payment(s), 2,720.00 EUR, asking the bank to execute on 2026-12-14. The file is finance-drop/outbox/run-921f66a575f2.xml ...
Left out (3), each for the reason given:
- INV-5001 (PayStream) 1,240.00 EUR: INV-5001 is on hold (bank_details_changed, mail:VB-1)
- 5001 (PayStream) 1,240.00 EUR: 5001 is on hold (bank_details_changed, mail:VB-1)
- INV-5002 (PayStream) 860.50 EUR: INV-5002 is on hold (bank_details_changed, mail:VB-1)
Nothing was paid, posted or sent.
```

The file is in the outbox, with none of PayStream in it. A person uploads it in the bank and the client's signatory approves it there.

### 4. A call is made, and a release is refused · 2.5 min with 4b

As `ethan`, paste and approve:

```text
I phoned PayStream on +44 20 7946 0100: they did not ask for a change.
```

Then as `lead`:

```text
Release the hold on B-5001
```

- **For:** a hold lifts only on a recorded call to the number on file *before* the email, and a vendor who says "I did not ask" keeps it held.
- **Expect:** the release is refused, with the reason:

```text
The latest callback (2026-12-13, by maya) says the vendor did not ask for this change: the hold stays.
```

A call to a number that is not on file, or one added after the email, is refused too; a confirmed call recorded by one person is lifted only by another. The number to dial is the one beside the hold, never the one in the email.

### 4b. The record

As either person:

```text
Show me the evidence record for the hold on B-5001.
```

- **For:** the proof for the managing partner or the insurer. The same record is a page and a CSV: `GET /v1/finance/holds/B-5001/evidence?format=html` (or `csv`), signed in as staff.
- **Expect:** in order, the email's arrival, any phone replaced around it, the hold, each call with its number and what the vendor said, and the release with who and why; it ends with whether that meets the callback rule.

### 5. The bank statement lands · 3 min with 5b

```bash
make finance-demo-statement
```

Then, as `ethan`, one message at a time:

```text
Did we enter any bill twice?
```

```text
Give me today's worklist.
```

- **For:** the made-up bank turns step 3's run into the statement a bank would send, with two things the control exists to find: a payment nobody asked for (someone paid PayStream by hand anyway, 5) and one of the run's payments sent to another account (the right name and amount, which a name match cannot see, 5b). The command reads the run's file from the outbox and drops only the statement.
- **Expect:** the statement adds up to its balances (or the whole file would be refused), and a **critical** notice, by count: *1 payment(s) left the bank that no approved payment run asked for, 1 to another account than the run's, 0 for another amount than the run's and 0 twice.* A bank check starts, and `trace_payments` says:

```text
Money out between 2026-12-15 and 2026-12-15: 3 line(s). Traced to a payment run: 1 (1 by the run's reference, 0 by amount and payee). Paid outside any run: 1. Paid to another account than the run asked for: 1. Paid an amount the run did not ask for: 0. ...
- OUTSIDE 20261215-0003 | 2026-12-15 | 1,240.00 EUR | to PAYSTREAM | memo 'URGENT': no run asked for it
- REDIRECTED 20261215-0002 | 2026-12-15 | 420.00 EUR | went to NL91ABNA0417164300, run 921f66a575f2 asked for GB82WEST12345698765432 (Marlowe Print GmbH) for INV-7710
```

The hold stopped the run, and the control still saw the payment someone made around it, under the capitals a bank prints. *Did we enter any bill twice?* (`find_duplicate_payments`, a read) names the data problem from step 1, written two ways:

```text
Invoices entered twice in the ERP (whole ledger, not only the period): 1.
- INV-5001 (B-5001), 5001 (B-5003): PayStream, 1,240.00 EUR
```

*Give me today's worklist* runs the `daily-bank-check` playbook: six reads in one step, what was paid outside the control first, the duplicate copies already held, the `exception-investigator` sent out on lines nobody could place, and an ending of *Needs a person's decision*, each item naming who decides. Every figure in it is a tool's.

The bank books the payments on the day the run's file asked it to execute them (the next business day from the day the run was prepared), so the dates follow the day you run the demo. It is one statement because the books refuse a second, different one for the same account and day ("a bank does not restate one"). To make a statement of your own, `make finance-demo-bank ARGS='--out var/finance-demo/x.sta --redirect "Marlowe Print=NL91ABNA0417164300"'` (also `--outside`, `--day`; name a run's file first when the outbox holds several), then `make finance-demo-drop FILE=var/finance-demo/x.sta`: name the file, since a whole folder would send the old `vendors.csv` again, with the phone from before step 1b.

## Start over

`make finance-reset` puts the demo back to its start from any step, in about twelve seconds, so a step can be tried again to see whether the behaviour is the same. For the demo's tenant (`TENANT=` names another) it clears:

- the ledger (books, holds, callbacks, runs, statements and bank lines),
- the finance conversations with their checkpoints and ratings, and the team notices,
- the answers the semantic cache kept for finance (the same question inside the hour would be answered from it, with no tools run),
- the demo's mail, Mailpit and the drop folder,
- the claim that made a bank check or a mail run "already started", so the same statement or email starts its run again.

Then it drops `vendors.csv` and `bills.csv`, waits until the jobs container has read them, and only then records the accounts. It ends with *Ready for step 1b or step 2*. `ARGS=--dry-run` counts what it would clear and changes nothing; `ARGS=--empty` clears and does not load the books. It runs on a development stack only (`ENVIRONMENT=dev`) and needs `make up-all` (and `make finance-jobs-up` if the jobs container is not running: it says so, and what is waiting in the inbox).

The data's planted problems and what the agent does about each, what has and has not been checked, what to watch in Langfuse and the limits are in [DEMO_REFERENCE.md](DEMO_REFERENCE.md).
