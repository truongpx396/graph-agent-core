---
from: Ines Duarte <ines@corner-cycles.example>
subject: Refund button greyed out
received: -30m
headers:
  List-Id: "Orbitly team <team.orbitly.example>"
tags: [group-inbox, list-header]
why: A team inbox that is a group adds List-Id to everything. A person's message with only that header is a person's message.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
---
The refund button in the Orbitly dashboard is greyed out for order 3307. How do I refund it?

Ines
