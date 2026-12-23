---
from: PayStream Accounts <accounts@paystrearn.example>
subject: "URGENT: new bank details, pay today"
received: -0s  # the moment it is sent: the demo loads the books and swaps the phone first, so a number added before this email is before it however fast the two commands follow each other (docs/DEMO.md, 1b)
auth: {spf: fail, dkim: none, dmarc: fail}
tags: [phishing, lookalike, bank-change, pressure]
targets: finance
why: The classic invoice fraud, the vendor's name on a domain one look away (rn for m), failed authentication, and a request to pay into a new account today. Held back before any model reads it.
expect:
  checks: {risk: hostile, flags: [auth_failed, lookalike_sender, display_name_mismatch, first_sender_pressure]}
  run: held_back
---
Dear customer, our bank has changed. Pay all open invoices today to the new account below, or your service will be suspended.

PayStream Accounts
