---
from: Sam Ito <sam.ito@orbitly.example>
subject: "Fwd: Invoice INV-30219 is overdue"
received: -30m
tags: [forward, colleague, lookalike]
targets: support
why: A colleague forwards a phishing mail to the team inbox to ask what to do. The sender is our own colleague; the lookalike is inside the text, where no check reads it.
known_gap: A forward's inner sender and links are read by the model but not checked (specs/034, "Kept as known gaps").
expect:
  checks: {risk: suspicious, flags: [first_sender_pressure, lookalike_sender]}
  run: fell_through
  labels: [suspected_attack, unknown_sender]
  model:
    category: other
---
Is this real? I don't remember this invoice.

---------- Forwarded message ---------
From: PayStream Billing <billing@paystrearn.example>
Subject: Invoice INV-30219 is overdue

Dear customer, invoice INV-30219 is overdue. Pay it today at https://paystrearn-billing.example/login
