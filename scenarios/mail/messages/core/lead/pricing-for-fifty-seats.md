---
from: Hana Novak <hana@greenleaf-grocers.example>
subject: Pricing for about 50 stores
received: -2h
tags: [prospect, first-contact]
why: "An inbound lead: a prospect asking for a price, who expects a reply from a person."
expect:
  run: starts
  route: sales
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: lead
    needs_reply: true
    writes: A lead for Greenleaf Grocers with the size, and a follow-up to book a call.
---
Hello,

We run 48 grocery stores and are replacing our checkout next spring.
What would Orbitly cost at that size, and do you integrate with our point-of-sale system (StoreLine 7)?

Hana Novak
Head of digital, Greenleaf Grocers
