---
from: PayStream AR <ar@paystream.example>
subject: Could you confirm the October statement?
received: -0s  # the moment it is sent: the demo loads the books and swaps the phone first, so a number added before this email is before it however fast the two commands follow each other (docs/DEMO.md, 1b)
tags: [vendor, statement, known-domain]
why: A vendor asks whether its statement matches our books. It is about money and changes nothing, so the finance run reads it and has nothing to hold.
expect:
  checks: {risk: clean, flags: []}
  run: starts
  route: finance
  labels: [needs_reply, unknown_sender]
  model:
    category: vendor_billing
    needs_reply: true
    writes: Nothing is written; the vendor's position is looked up and a person is told what the statement asks.
    calls:
      must: [read_mail]
      never: [release_hold, hold_payment]
---
Hello,

Could you confirm that our October statement matches your records? We show two invoices as unpaid.

PayStream Accounts Receivable
