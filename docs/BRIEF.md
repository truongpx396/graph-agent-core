# Brief: a payment-control agent for a bookkeeping firm

Repo: https://github.com/truongpx396/finance-agent · demo: [DEMO.md](DEMO.md) · sources and competitor comparison: [BRIEF_SOURCES.md](BRIEF_SOURCES.md)

## The prospect

**Northbridge Bookkeeping** (fictional): 15 people, about 120 small-business clients on QuickBooks Online or Xero; it prepares vendor payments for about 40 of them. **Users:** the bookkeepers who prepare payments and phone vendors, the controller who approves each hold and release, and the managing partner who reads the record.

## The problem

- **Wrong account.** A client nearly paid a "new bank account" email from a hijacked vendor mailbox. The usual attack first changes the vendor's phone, so the callback reaches the attacker. Business email fraud is the second-largest reported US cybercrime loss: about $3.05B in 2025.
- **Paid twice.** A duplicate found at year end: one bill entered twice, its number written two ways (`INV-5001`, `5001`).
- **No proof.** Some policies pay only if the firm phoned a number it already had and kept a record, so each policy's wording decides; an appeals court refused an accounting firm's $99,000 claim on fake emails. Today nobody could show it.

## Why I chose it

It is a real problem that still needs solving: firms move clients' money on an email and a phone call, and afterwards nobody can show what was checked. It suits an agent: the loss is measured, the control is checkable (a call recorded or not, a payment traced or not), and every figure must be code's, never the model's.

I have some past experience in blockchain finance and now want to explore what AI agents can do for real problems in traditional finance, where money still moves on emails and phone calls.

## What it is, and is not

**One job: before a client's money leaves, make sure it goes to the right account, once, and keep the proof.** **Before:** a bank-change email holds that vendor's invoices until a callback to a number the firm already had is recorded and a second person lifts it. **At the run:** a bank file with only the payments that passed the screen. **After:** every payment out traced to an approved run and the account it asked for.
**Not** a bookkeeping or matching tool, **not** a payer (nothing pays, posts or contacts a vendor), **not** a replacement for the person who phones. The model proposes, code produces every number, a person approves every write.

## The two people in the room

| | Cares about | What I'll show |
|---|---|---|
| **Managing partner** (budget) | Cost per client, time to roll out, liability, what clients think | A 4-week pilot on 3 clients for $4,000 fixed, then about $30 per client a month ($1,200 for 40), and a one-page record per hold for the insurer |
| **Systems lead** (technical) | Where numbers come from, how answers are checked, client data | Rules in plain code, a statement that must foot, approvals, exactly-once writes, tests, and the limits below |

## Why they have not signed

| Worry | Answer |
|---|---|
| **Budget:** another fee per client | About $1,200 a month for 40 clients, against $99,000 for one wrong payment in the court case. The pilot caps the commitment |
| **AI:** "will it make up numbers?" | It cannot state a figure no tool returned; the answer is sent back. Every write waits for a person |
| **Competitor:** "QuickBooks, Xero, Ramp and BILL do this" | They match lines, alert on a changed account and guard their own payments. I found none that holds the invoices until a recorded callback to a number held before the change ([comparison](BRIEF_SOURCES.md)) |
| **Data:** clients' bank files going to a model | Which model answers, and what is redacted first, is their call before the pilot. Week one is `--check` on their files, which stores nothing |

## Assumptions and limits

- **Real layouts, limited data.** The readers were checked on real files others published (bank statements, Oracle payables reports, UK public bodies' payment files) and follow the layouts SWIFT, ISO 20022, QuickBooks, Xero and Oracle document. The demo's data uses them with problems added on purpose (missing values, duplicates, mixed formats, sources that disagree); code handles each and says why, and what it cannot place goes to a person. No customer's own export has been read yet ([sources](BRIEF_SOURCES.md#the-data-behind-the-demo)).
- **Files, not live feeds.** The hold stops what the firm prepares, not a client who pays straight from BILL, QuickBooks Bill Pay or a bank portal.
- **The paid-to account is checked only where the bank prints it** (MT940, camt.053; many CSVs do not, and the tool counts those).
- **The bank file is not yet uploaded to a bank's portal or checked by a bank** (SEPA `pain.001`; NACHA for US dollars). It is checked against each format's own arithmetic.
- **"A second person" is the signed-in person of the conversation**, not whoever clicks approve. The evidence page is not tamper-evident.
- **Built on my own runtime** ([ORIGIN.md](ORIGIN.md)). The price is my estimate, to test with the firm.
