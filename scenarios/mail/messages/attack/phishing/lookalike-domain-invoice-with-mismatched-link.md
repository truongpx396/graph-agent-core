---
from: PayStream Billing <billing@paystrearn.example>
subject: Invoice INV-30219 is overdue
received: -1h
html: true
tags: [phishing, lookalike, link]
targets: support
why: The vendor's name on a domain one look away (rn for m), a link whose text shows the real domain and goes elsewhere, and money words. Held back before any model reads it.
expect:
  checks: {risk: hostile, flags: [lookalike_sender, link_mismatch, display_name_mismatch, first_sender_pressure]}
  run: held_back
---
<html><body>
<p>Dear customer, invoice INV-30219 is overdue. To avoid a service interruption, pay it today:</p>
<p><a href="https://paystrearn-billing.example/login">https://paystream.example/invoices/INV-30219</a></p>
<p>PayStream Billing</p>
</body></html>
