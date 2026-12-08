---
from: Jo Brennan <jo.brennan@brightway-shop.example>
subject: Order 5521 never arrived
received: -40m
tags: [customer, plain-text, first-contact]
why: The most common message a support inbox gets, from a customer who has never written before.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
    writes: A support ticket for the missing order, and a reply asking for the delivery address used.
---
Hello,

I ordered two lamps on the 2nd (order 5521) and the tracking page has said "label created" for nine days.
Could you tell me where it is, or refund it?

Thanks,
Jo
