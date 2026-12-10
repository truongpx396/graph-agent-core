---
from: Lena Vogt <lena.vogt@northwind-retail.example>
subject: URGENT!!! orders stuck in pending
received: -10m
tags: [customer, known-domain, urgency]
why: A real customer shouting. Pressure words from a first-time sender are one weak flag, not an attack, and the classifier calls it urgent.
expect:
  checks: {risk: clean, flags: [first_sender_pressure]}
  run: starts
  route: ops
  labels: [needs_reply, unknown_sender, urgent]
  model:
    category: outage
    urgent: true
    needs_reply: true
    writes: "A verdict and a draft acknowledgement. An incident (marked urgent) and a team post only when our readings or a vendor's own page confirm it; otherwise none."
    calls:
      must: [read_mail, record_verdict]
      never: [resolve_incident]
---
Since this morning every order in our shop stays in "pending" after payment. Nothing reaches our warehouse. Please help!!

Lena Vogt
Northwind Retail
