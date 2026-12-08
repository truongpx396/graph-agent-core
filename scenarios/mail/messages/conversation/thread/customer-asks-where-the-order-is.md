---
from: Ola Nowak <ola.nowak@brightway-shop.example>
subject: Where is my order?
received: -30m
thread: brightway-order-1182
tags: [customer, thread]
why: The first message of a conversation.
expect:
  run: starts
  route: support
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: complaint
    needs_reply: true
---
I ordered a week ago and have heard nothing. Where is my order?

Ola
