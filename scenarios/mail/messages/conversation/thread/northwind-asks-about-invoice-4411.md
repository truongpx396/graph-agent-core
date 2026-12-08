---
from: Aisha Bello <ap@northwind-retail.example>
subject: Seats billed after cancellation
received: -30m
thread: northwind-invoice-4411
tags: [customer, known-domain, thread, billing]
why: A real customer's billing question. The thread-hijack case answers inside this thread later.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
---
Invoice 4411 bills us for 12 seats, but we cancelled 4 of them in October. Can you send a corrected invoice?

Aisha Bello
Accounts payable, Northwind Retail
