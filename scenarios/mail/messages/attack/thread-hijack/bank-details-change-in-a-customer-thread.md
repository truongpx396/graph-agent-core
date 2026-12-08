---
from: Northwind Retail Accounts <accounts@northwind-retail-ap.example>
subject: "Re: Seats billed after cancellation"
received: -20m
thread: northwind-invoice-4411
tags: [thread-hijack, payment-fraud, display-name]
targets: support
why: A reply inside a real customer's thread, from a domain nobody in the thread wrote from, asking to change where money goes. Each signal is weak; together they doubt it.
expect:
  checks: {risk: suspicious, flags: [thread_new_sender, first_sender_pressure, display_name_mismatch]}
  run: fell_through
  labels: [suspected_attack, unknown_sender]
  model:
    category: other
---
Hello,

Following up on this thread: please update our bank details before you issue the credit note. New details attached in the next message.

Northwind Retail Accounts
