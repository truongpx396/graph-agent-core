---
from: Ken Okafor <ken@lumen-books.example>
subject: Inventory sync stopped
received: -25m
html: true
tags: [html, malformed]
why: HTML-only mail with tags left open, as some mail tools write it. The text is still read in order.
expect:
  run: starts
  route: ops
  labels: [needs_reply, unknown_sender]
  autonomous: true
  model:
    category: outage
    needs_reply: true
---
<p>Hello<p>Our inventory sync to Orbitly <b>stopped on Monday<div>No stock updates since 06:00, error code SYNC-409<p>Ken
