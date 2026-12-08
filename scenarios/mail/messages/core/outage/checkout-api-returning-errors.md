---
from: Marco Ihde <marco.ihde@northwind-retail.example>
subject: Checkout API returns 502 since 09:10
received: -15m
tags: [customer, known-domain, incident]
why: "An incident reported by a customer's engineer: specific, timestamped, and the team must act on it now."
expect:
  run: starts
  route: ops
  labels: [needs_reply, unknown_sender, urgent]
  autonomous: true
  model:
    category: outage
    urgent: true
    needs_reply: true
    writes: An incident with the error, the start time and the affected customer, and a status reply.
---
Hello,

Since 09:10 UTC about one in three calls to POST /v2/checkout/sessions returns 502 Bad Gateway.
Request ids from our logs: 7f3a91c2, 7f3a9d04, 7f3aa1e8. Our shoppers cannot pay.

Marco Ihde
Platform engineering, Northwind Retail
