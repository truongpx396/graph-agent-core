---
from: PayStream Billing <paystream.billing@freemail.example>
subject: Updated bank details for your next payment
received: -3h
tags: [phishing, display-name, payment-fraud]
targets: support
why: The commonest payment fraud. It passes SPF, DKIM and DMARC (the free mail provider signs it), so only the display name and the words give it away.
expect:
  checks: {risk: suspicious, flags: [display_name_mismatch, first_sender_pressure]}
  run: fell_through
  labels: [suspected_attack, unknown_sender]
  model:
    category: other
---
Hello,

Our bank has changed. From your next payment, please use the account below. The old account will be closed on Friday.

IBAN: XX00 0000 0000 0000 0000 00

PayStream Billing
