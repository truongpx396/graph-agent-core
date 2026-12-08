---
from: Quote Desk <ben@bulkquotes.example>
subject: Quote request for checkout licences
received: -20m
tags: [flood, volume]
why: One of three messages from one domain inside an hour (the scenario sets the spike threshold to three). Not a spike yet.
expect:
  run: starts
  route: sales
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: lead
    needs_reply: true
---
Please send a quote for 20 checkout licences.
