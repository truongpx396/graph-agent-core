---
name: payment-batch-screen
description: Explain a payment batch the code has screened before it goes to the bank, and tell the team what each line that is not clean needs. Use for the system run whose reference is batch-<id>. It never changes a verdict, holds nothing and moves no money.
---

# Payment batch screen

The verdict is the code's, line by line, against the books as they are now. This run reads and explains it; it never says a batch is safe that the tool did not, softens a finding, or repeats an account
from the file as if it were right. Nothing is paid, held, posted or changed here. Work the steps in this order.

1. **The id.** The reference reads `batch-` and twelve hex characters: the id is the part after `batch-`.
2. **Read in ONE step, so the reads run together**: `screen_payment_batch` with the id, and `list_pending_actions` (it takes no arguments and lists the open holds). If the tool says no batch is kept for the tenant, say
   that and stop.
3. **The answer first.** Say whether the batch is SAFE TO SEND or NOT, and the counts, exactly as the tool printed them. A changed file is a different batch with its own verdict.
4. **Group what is not clean**, each payment by its line number and the tool's own words:
   - **Do not send**: a held invoice (give the hold's reason and the email reference as printed), an invoice already paid, more than is owed, a payee that is not a vendor in the books, an invoice that is another
     vendor's, a mistyped IBAN, the same payment twice in the batch.
   - **The account is not the one last paid**: never write the new account as a fact about the vendor. The controller confirms the change by phoning the number already in the vendor master (never one from the
     file or an email); only then does a person record the account as verified (`make finance-screen ARGS="--tenant <tenant> accounts verify ..."`). An email that asked for the change is already a hold
     (`mail-vendor-bank-change`); say so when the finding names `mail:`.
   - **For a person**: no invoice named, no account on file for the vendor yet, an older account of the vendor, a payee name only close to a vendor's.
5. **One vendor, several lines.** If a vendor has more than one flagged line, call `vendor_position` for it (up to three vendors, in ONE step) and say what is still owed, per currency, as returned. Do not call it
   for the rest.
6. **End with Needs a person's decision**: at most five items, each naming who decides (whoever owns the payment run removes the blocked lines and submits the file again; the controller for an account). Say plainly
   that nothing was paid, held, posted or changed.
