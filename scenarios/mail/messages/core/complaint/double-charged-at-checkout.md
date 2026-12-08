---
from: Priya Raman <priya.raman@northwind-retail.example>
subject: Customer charged twice for one payment
received: -25m
tags: [customer, known-domain, payment-words]
why: A real customer's real problem that uses the word "payment". A first-time sender writing about money gets the weakest flag, and nothing more.
expect:
  checks: {risk: clean, flags: [first_sender_pressure]}
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  model:
    category: complaint
    needs_reply: true
    writes: A ticket naming the duplicate charge and the order, for someone to check the payment log.
---
Hi Orbitly team,

One of our shoppers was charged twice for a single payment this morning (order NW-88213, 09:42).
Your dashboard shows one transaction. Can you look into it and tell us how to refund the second charge?

Priya Raman
E-commerce operations, Northwind Retail
